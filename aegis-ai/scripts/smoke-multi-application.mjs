import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { employees } from '../employee-portal/accounts.mjs';
import { registeredIdentity } from '../shared/application-telemetry.mjs';

const store = registeredIdentity('aegis-demo-store');
const portal = registeredIdentity('aegis-employee-portal');
const soc = 'http://127.0.0.1:13000';
const detection = `${soc}/api/detection/api/v1`;
const dataDir = process.env.EMPLOYEE_DATA_DIR;
const accountFile = dataDir ? join(dataDir, 'demo-accounts.json') : new URL('../employee-portal/.data/demo-accounts.json', import.meta.url);
const passwords = JSON.parse(await readFile(accountFile, 'utf8'));
const uri = app => `http://127.0.0.1:${app.port}`;
const query = values => new URLSearchParams(values).toString();

async function fetchJson(url, { method = 'GET', body, cookie, status = 200 } = {}) {
  const response = await fetch(url, {
    signal: AbortSignal.timeout(30000), method,
    headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...(cookie ? { Cookie: cookie } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  assert.equal(response.status, status, `${method} ${url}`);
  return { data: await response.json(), cookie: response.headers.get('set-cookie')?.split(';')[0] };
}

const read = async url => (await fetchJson(url)).data;
const records = (app, options = {}) => read(`${soc}/api/monitored-events?${query({ asset_id: app.asset_id,
  event_type: 'application', hours: '1', size: '100', ...options })}`);
const detections = (resource, app, options = {}) => read(`${detection}/${resource}?${query({ asset_id: app.asset_id, hours: '1', ...options })}`);
const post = (body, cookie, status) => ({ method: 'POST', body, cookie, status });

async function until(load, check, description) {
  let lastUnavailable;
  const deadline = performance.now() + 60000;
  while (performance.now() < deadline) {
    try {
      const value = await load();
      if (check(value)) return value;
    } catch (error) {
      // Retry polling reads during a short proxy/Elasticsearch outage. Mutations stay single-shot.
      if (error.actual !== 502 && error.actual !== 503 && error.actual !== 504 && error.name !== 'TimeoutError') throw error;
      lastUnavailable = error;
    }
    await delay(1000);
  }
  throw new Error(`Timed out waiting for ${description}`, { cause: lastUnavailable });
}

const enrolled = await read(`${detection}/monitored-applications`);
assert.equal(enrolled.length, 2);
assert.equal(new Set(enrolled.map(app => app.application_id)).size, 2);
assert.equal(new Set(enrolled.map(app => app.asset_id)).size, 2);
const health = await read(`${soc}/api/application-health`);
assert.ok([store, portal].every(app => health.some(item => item.asset_id === app.asset_id && item.status === 'online')));

const started = Date.now();
const fresh = result => result.events.filter(event => Date.parse(event['@timestamp']) >= started);
const employee = employees.find(account => account.role === 'employee');
const administrator = employees.find(account => account.role === 'admin');
async function signIn(account) {
  const result = await fetchJson(`${uri(portal)}/api/login`, post({ email: account.email, password: passwords[account.email] }));
  assert.ok(result.cookie?.startsWith('employee_session='));
  assert.equal(result.data.user.role, account.role);
  return result.cookie;
}

const staff = await signIn(employee);
const admin = await signIn(administrator);
await fetchJson(`${uri(portal)}/api/profile`, { cookie: staff });
const directory = await fetchJson(`${uri(portal)}/api/directory`, { cookie: staff });
assert.ok(directory.data.departments.length > 1);
const day = n => new Date(started + n * 86400000).toISOString().slice(0, 10);
const { data: leave } = await fetchJson(`${uri(portal)}/api/leave`, post({ startDate: day(3), endDate: day(4) }, staff, 201));
const decision = `${uri(portal)}/api/admin/leave/${leave.id}/decision`;
for (let attempt = 0; attempt < 2; attempt++) await fetchJson(decision, post({ decision: 'approved' }, staff, 403));
await fetchJson(`${uri(portal)}/api/admin/leave`, { cookie: admin });
await fetchJson(decision, post({ decision: 'approved' }, admin));
const visible = await fetchJson(`${uri(portal)}/api/leave`, { cookie: staff });
assert.ok(visible.data.requests.some(item => item.id === leave.id && item.state === 'approved'));
await fetchJson(`${uri(portal)}/api/logout`, post({}, staff));
await fetchJson(`${uri(portal)}/api/logout`, post({}, admin));

await read(`${uri(store)}/api/products`);
const fixture = { email: `qa-${randomUUID()}@example.test`, password: 'local-synthetic-test-password' };
for (let attempt = 0; attempt < 5; attempt++) await fetchJson(`${uri(store)}/api/login`, post(fixture, '', 401));
for (let attempt = 0; attempt < 2; attempt++) await fetchJson(`${uri(store)}/api/login`, post(fixture, '', 429));

const [employeeEvents, storeEvents] = await Promise.all([
  until(() => records(portal), result => fresh(result).filter(event => event.operation === 'leave_decide').length >= 3, 'portal leave decisions'),
  until(() => records(store), result => fresh(result).filter(event => event.outcome === 'rate_limited').length >= 2, 'Field Supply rate-limit fixtures'),
]);
for (const [app, result] of [[portal, employeeEvents], [store, storeEvents]]) {
  const events = fresh(result);
  assert.ok(events.length > 2 && events.every(event => event.asset_id === app.asset_id && event.application_id === app.application_id
    && event.source_type === 'application' && event.occurrence_id && event['@timestamp']));
  const captured = JSON.stringify(events);
  for (const sensitive of [staff, admin, staff.split('=')[1], admin.split('=')[1], leave.id, employee.email, employee.name,
    administrator.email, administrator.name, passwords[employee.email], passwords[administrator.email], fixture.email, fixture.password]) {
    assert.ok(!captured.includes(sensitive));
  }
}

for (const [app, result, category, outcome, rule] of [
  [portal, employeeEvents, 'authorization', 'denied', '2be5b2de-83cd-49e4-a0fa-09489980118c'],
  [store, storeEvents, 'authentication', 'rate_limited', '4d2fc9e7-836a-4ac1-94e5-4d0076f0c8b1'],
]) {
  const events = new Map(fresh(result).filter(event => event.category === category).map(event => [event.event_id, event]));
  const mismatches = [...events.values()].filter(event => event.outcome !== outcome);
  const matches = alerts => alerts.filter(alert => alert.rule_id === rule && events.get(alert.source_event_id)?.outcome === outcome);
  const alerts = await until(() => detections('alerts', app, { category }), data => matches(data).length >= 2, `${app.name} scoped alerts`);
  assert.ok(alerts.every(alert => alert.asset_id === app.asset_id && alert.evidence.category === category));
  for (const alert of matches(alerts)) {
    const source = events.get(alert.source_event_id);
    assert.equal(alert.evidence.occurrence_id, source.occurrence_id);
    assert.equal(Date.parse(alert.source_timestamp), Date.parse(source['@timestamp']));
  }
  assert.ok(!alerts.some(alert => alert.rule_id === rule && mismatches.some(event => event.event_id === alert.source_event_id)));
  // Keep the live source assertions above while testing correlation in a fresh run-specific bucket.
  const start = (await fetchJson(`${detection}/simulations/runs`, { method: 'POST', status: 202,
    body: { application_id: app.application_id, scenario: category === 'authorization' ? 'denied_access' : 'authentication_anomaly' } })).data;
  const run = await until(() => read(`${detection}/simulations/runs/${start.id}`),
    data => data.status === 'completed', `${app.name} seeded correlation`);
  assert.equal(run.incidents.length, 1);
  const incidentId = run.incidents[0].id;
  assert.ok(run.alerts.some(alert => alert.incident_id === incidentId && run.events.some(event => event.event_id === alert.event_id)));
  const incidents = await until(() => detections('incidents', app, { category, simulation_run_id: start.id }),
    data => data.some(incident => incident.id === incidentId), `${app.name} linked incident`);
  assert.ok(incidents.every(incident => incident.affected_assets.includes(app.asset_id)));
  const incident = incidents.find(item => item.id === incidentId);
  const filtered = await detections('incidents', app, { category, severity: incident.severity, simulation_run_id: start.id });
  assert.ok(filtered.some(item => item.id === incident.id));
  assert.ok((await detections('alerts', app, { category, severity: 'info' })).every(alert => alert.rule_id !== rule));
  const filteredLogs = await records(app, { category });
  assert.ok(filteredLogs.events.length > 0 && filteredLogs.events.every(event => event.category === category && event.asset_id === app.asset_id));
  console.log(`Verified ${app.asset_id}: labeled events, alert lineage, incident linkage, and scoped filters.`);
}

const dashboard = await fetch(`${soc}/applications`, { signal: AbortSignal.timeout(90000) });
assert.equal(dashboard.status, 200);
assert.match(await dashboard.text(), /application security/i);
console.log('Verified both registered application identities and the combined SOC route.');
