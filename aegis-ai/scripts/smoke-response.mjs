import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { setTimeout as delay } from 'node:timers/promises';

const gateway = 'http://127.0.0.1:18000/api/v1';
const detector = 'http://127.0.0.1:18004/api/v1';
const agent = 'http://127.0.0.1:18005/api/v1';
const env = Object.fromEntries((await readFile(new URL('../.lab-auth/lab.env', import.meta.url), 'utf8'))
  .split(/\r?\n/).filter(line => line.includes('=')).map(line => line.split('=', 2)));
const adminEmail = env.AEGIS_LAB_ADMIN_EMAIL || 'admin@aegis.example.com';
const users = {
  analyst: { username: 'lab-analyst', email: 'analyst@aegis.example.com', role: 'soc_analyst', password: env.AEGIS_LAB_ANALYST_PASSWORD },
  reviewer: { username: 'lab-reviewer', email: 'reviewer@aegis.example.com', role: 'soc_lead', password: env.AEGIS_LAB_REVIEWER_PASSWORD },
};

async function request(url, { token, body, method, status = 200, origin, cookie } = {}) {
  const result = await fetch(url, { method: method ?? (body ? 'POST' : 'GET'), signal: AbortSignal.timeout(60_000),
    headers: { ...(token ? { Authorization: 'Bearer ' + token } : {}), ...(origin ? { Origin: origin } : {}),
      ...(cookie ? { Cookie: cookie } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  if (status !== null) assert.equal(result.status, status, url);
  return result;
}
const read = async (...args) => (await request(...args)).json();

const previousAdmin = await request(gateway + '/auth/login', {
  body: { email: adminEmail, password: env.AEGIS_LAB_ADMIN_ROTATED }, status: null,
});
let admin;
if (previousAdmin.ok) admin = (await previousAdmin.json()).access_token;
else {
  const first = await read(gateway + '/auth/login', { body: { email: adminEmail, password: env.AEGIS_LAB_ADMIN_PASSWORD } });
  assert.equal(first.user.must_change_password, true);
  await request(gateway + '/auth/change-password', { token: first.access_token,
    body: { current_password: env.AEGIS_LAB_ADMIN_PASSWORD, new_password: env.AEGIS_LAB_ADMIN_ROTATED } });
  admin = (await read(gateway + '/auth/login', { body: { email: adminEmail, password: env.AEGIS_LAB_ADMIN_ROTATED } })).access_token;
}
for (const user of Object.values(users)) {
  const response = await request(gateway + '/users', { token: admin, body: user, status: null });
  assert.ok([201, 409].includes(response.status), 'Provisioning fictional SOC account failed');
  user.session = await read(gateway + '/auth/login', { body: { email: user.email, password: user.password } });
}
const analyst = users.analyst.session.access_token;
const reviewer = users.reviewer.session.access_token;
if (process.argv.includes('--provision-only')) {
  await Promise.all([admin, analyst, reviewer].map(token => request(gateway + '/auth/logout', { token, method: 'POST' })));
  console.log('Verified fictional analyst and reviewer accounts.');
  process.exit(0);
}
await request(detector + '/rules', { status: 200 });

async function eventually(get, expected, description) {
  const deadline = performance.now() + 180_000;
  while (performance.now() < deadline) {
    const value = await get();
    if (expected(value)) return value;
    await delay(1000);
  }
  throw new Error(description);
}
async function simulate(application_id, scenario) {
  const start = await read(detector + '/simulations/runs', { body: { application_id, scenario, seed: 77 }, status: 202 });
  return eventually(() => read(detector + '/simulations/runs/' + start.id),
    run => run.status === 'completed', 'Simulation did not complete');
}
async function proposal(app, scenario) {
  const run = await simulate(app, scenario);
  assert.equal(run.incidents.length, 1);
  const incident = run.incidents[0].id;
  const reportUrl = agent + '/investigations/' + incident + '/report';
  const report = await eventually(async () => {
    const result = await request(reportUrl, { status: null });
    if (!result.ok) return null;
    const observation = await result.json();
    assert.notEqual(observation.response.status, 'withheld', observation.limitations?.join(' '));
    return observation;
  }, result => result?.response.task_id, 'Response proposal not available');
  assert.deepEqual(report.application_ids, [app]);
  assert.equal(report.simulation_run_id, run.id);
  assert.ok(report.knowledge.length > 0);
  assert.ok(report.shadow_scores.length > 0);
  return { base: agent + '/tasks/' + report.response.task_id, reportUrl };
}

for (const [app, scenario] of [['aegis-demo-store', 'authentication_anomaly'], ['aegis-employee-portal', 'suspicious_data_access']]) {
  const { base, reportUrl } = await proposal(app, scenario);
  const approve = (options = {}) => request(base + '/approve', { method: 'PATCH', body: { approved_by: 'spoofed' }, ...options });
  await approve({ status: 401 });
  await approve({ token: analyst, status: 403 });
  await approve({ cookie: 'aegis_soc_session=' + reviewer, origin: 'http://localhost:19999', status: 403 });
  await request(base + '/execute', { method: 'POST', token: reviewer, status: 400 });
  const results = await Promise.all([approve({ token: reviewer, status: null }), approve({ token: reviewer, status: null })]);
  assert.deepEqual(results.map(result => result.status).sort(), [200, 400]);
  const approved = await results.find(result => result.ok).json();
  assert.equal(approved.approved_by, users.reviewer.username);
  assert.equal(approved.status, 'completed');
  assert.ok(approved.actions_results.every(item => item.result_data?.simulated === true));
  const audit = await read(base + '/audit', { token: analyst });
  assert.deepEqual(audit.map(item => item.stage), ['proposed', 'pending_approval', 'approved', 'simulating', 'simulated_execution']);
  assert.equal(audit[2].actor_id, users.reviewer.session.user.id);
  assert.equal(audit[2].actor_role, 'soc_lead');
  const report = await read(reportUrl + '?download=true');
  assert.equal(report.response.status, 'completed');
  assert.ok(report.response.actions.length && report.response.actions.every(item => item.simulated));
  const normal = await simulate(app, 'normal_activity');
  assert.equal(normal.incident_count, 0);
  console.log(app + ' · authenticated approval · one simulation · report exported');
}
const rejected = await proposal('aegis-employee-portal', 'denied_access');
await request(rejected.base + '/reject', { method: 'PATCH', token: analyst, body: {}, status: 403 });
await request(rejected.base + '/reject', { method: 'PATCH', token: reviewer, body: {} });
await request(rejected.base + '/execute', { method: 'POST', token: reviewer, status: 400 });
const rejectedAudit = await read(rejected.base + '/audit', { token: analyst });
assert.equal(rejectedAudit.at(-1).stage, 'rejected');
assert.deepEqual((await read(rejected.reportUrl)).response.actions, []);
await request(gateway + '/auth/logout', { token: reviewer, method: 'POST' });
await request(rejected.base + '/audit', { token: reviewer, status: 401 });
console.log('Verified rejection, no simulated actions after rejection, and token revocation.');
