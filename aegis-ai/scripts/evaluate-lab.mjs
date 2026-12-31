import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { setTimeout as sleep } from 'node:timers/promises';
import { employees } from '../employee-portal/accounts.mjs';

const detector = 'http://127.0.0.1:18004/api/v1';
const agent = 'http://127.0.0.1:18005/api/v1';
const gateway = 'http://127.0.0.1:18000/api/v1';
const collector = 'http://127.0.0.1:18002/api/v1';
const output = new URL('../docs/final/', import.meta.url);
const mode = process.argv.includes('--live') ? 'model_prioritized' : 'deterministic';
const repetitions = Number(process.env.AEGIS_EVALUATION_REPETITIONS || 3);
assert.ok(Number.isInteger(repetitions) && repetitions > 0 && repetitions <= 5);
const applications = [
  ['aegis-demo-store', 'authentication_anomaly', 'auth-review-v1', 'catalog_view'],
  ['aegis-employee-portal', 'suspicious_data_access', 'data-review-v1', 'profile_view'],
];

const credentials = Object.fromEntries((await readFile(new URL('../.lab-auth/lab.env', import.meta.url), 'utf8'))
  .trim().split(/\r?\n/).filter(line => line.includes('=')).map(line => line.split('=', 2)));

async function request(url, { body, method, token, cookie, status = 200 } = {}) {
  const response = await fetch(url, {
    method: method ?? (body ? 'POST' : 'GET'), signal: AbortSignal.timeout(90000),
    headers: { ...(token ? { Authorization: 'Bearer ' + token } : {}), ...(cookie ? { Cookie: cookie } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (status !== null) assert.equal(response.status, status, url);
  return response;
}
const read = async (...args) => (await request(...args)).json();

async function until(load, ready, label) {
  const deadline = performance.now() + 110_000;
  while (performance.now() < deadline) {
    const value = await load();
    if (ready(value)) return value;
    await sleep(400);
  }
  throw new Error('Timed out waiting for ' + label);
}

async function runFixture(application_id, scenario, seed) {
  const { id } = await read(detector + '/simulations/runs', { body: { application_id, scenario, seed }, status: 202 });
  const result = await until(() => read(detector + '/simulations/runs/' + id),
    run => ['completed', 'partial', 'failed'].includes(run.status), application_id + '/' + scenario);
  assert.equal(result.status, 'completed', result.error ?? undefined);
  return result;
}

const liveStart = Date.now();
await request('http://127.0.0.1:13010/');
await read('http://127.0.0.1:13010/api/products');
await request('http://127.0.0.1:13020/');
const employee = employees.find(person => person.role === 'employee');
const portalPasswords = JSON.parse(await readFile(new URL('../employee-portal/.data/demo-accounts.json', import.meta.url), 'utf8'));
const portalLogin = await request('http://127.0.0.1:13020/api/login',
  { body: { email: employee.email, password: portalPasswords[employee.email] } });
const cookie = portalLogin.headers.get('set-cookie')?.split(';')[0];
assert.ok(cookie);
await read('http://127.0.0.1:13020/api/profile', { cookie });
await read('http://127.0.0.1:13020/api/logout', { cookie, body: {} });
const liveChecks = [];
for (const [application, , , operation] of applications) {
  const query = new URLSearchParams({ event_type: 'application', asset_id: application + '-local', size: '100' });
  const result = await until(() => read(collector + '/telemetry/search?' + query),
    data => data.events.some(event => event.operation === operation && Date.parse(event['@timestamp']) >= liveStart
      && !event.simulation_run_id && event.application_id === application), 'live telemetry for ' + application);
  const event = result.events.find(event => event.operation === operation && Date.parse(event['@timestamp']) >= liveStart
    && !event.simulation_run_id && event.application_id === application);
  liveChecks.push({ application, event_id: event.event_id, operation });
}

const { access_token: reviewer } = await read(gateway + '/auth/login', {
  body: { email: 'reviewer@aegis.example.com', password: credentials.AEGIS_LAB_REVIEWER_PASSWORD },
});
const difference = (end, start) => {
  const value = Date.parse(end) - Date.parse(start);
  assert.ok(Number.isFinite(value) && value >= 0, 'Missing or inconsistent observed timestamps');
  return value;
};
const samples = [];
const stages = ['monitor', 'logs', 'detection', 'investigation', 'knowledge', 'explanation', 'response', 'report'];
const archiveReports = new Map();
try {
  for (let count = 0; count < repetitions; count++) {
    for (const [application, scenario, citation] of applications) {
      const run = await runFixture(application, scenario, 81 + count);
      assert.equal(run.alerts.length, 2);
      assert.equal(run.incidents.length, 1);
      const incident = run.incidents[0].id;
      const investigation = agent + '/investigations/' + incident;
      const detail = await until(async () => {
        const response = await request(investigation, { status: null });
        return response.ok ? response.json() : null;
      }, item => item?.response_task_id && ['completed', 'degraded'].includes(item.status), 'investigation ' + incident);
      for (const stage of stages) assert.ok(detail.history.some(item => item.role === stage && item.finished_at));
      const report = await read(investigation + '/report');
      assert.equal(report.explanation.mode, mode, JSON.stringify(report.explanation));
      const document = report.knowledge.find(item => item.id === citation);
      assert.ok(document);
      assert.equal((await read('http://127.0.0.1:18005' + document.source)).excerpt, document.excerpt);
      assert.ok(report.explanation.findings.every(finding => report.alerts.some(alert =>
        alert.id === finding.alert_id && alert.event_id === finding.event_id)));
      assert.deepEqual(report.application_ids, [application]);
      assert.ok(report.shadow_scores.some(item => item.model_version.startsWith('application-')));
      assert.equal(report.response.status, 'pending_approval');
      const task = agent + '/tasks/' + detail.response_task_id;
      await request(task + '/approve', { method: 'PATCH', token: reviewer, body: { notes: 'Controlled laboratory evaluation' } });
      const history = await read(task + '/audit', { token: reviewer });
      const audit = name => history.find(item => item.stage === name)?.occurred_at;
      const exported = await request(investigation + '/report?download=true');
      assert.match(exported.headers.get('content-disposition'), /attachment/i);
      const finished = await exported.json();
      assert.equal(finished.response.status, 'completed');
      assert.ok(finished.response.actions.length > 0 && finished.response.actions.every(item => item.simulated));
      const events = await until(() => read(collector + '/telemetry/search?' + new URLSearchParams({
        event_type: 'application', simulation_run_id: run.id, size: '20',
      })), data => data.events.length === run.events.length, 'Elasticsearch run ' + run.id);
      const observed = run.events.map(event => {
        const found = events.events.find(item => item.event_id === event.event_id);
        assert.equal(found.occurrence_id, event.occurrence_id);
        return { event_id: event.event_id, ingest_ms: difference(found.ingested_at, event.timestamp),
          queue_ms: difference(event.detection_timing.started_at, found.ingested_at),
          detection_ms: event.detection_timing.duration_ms,
          detection_finished_at: event.detection_timing.finished_at, timestamp: event.timestamp };
      });
      const detection = observed.filter(event => run.alerts.some(alert => alert.event_id === event.event_id))
        .sort((left, right) => Date.parse(left.detection_finished_at) - Date.parse(right.detection_finished_at))[0];
      const investigationStarted = detail.history[0].started_at;
      const investigationFinished = detail.history.at(-1).finished_at;
      samples.push({ application, run_id: run.id, incident_id: incident, observed,
        detect_ms: difference(detection.detection_finished_at, detection.timestamp),
        investigation_ms: difference(investigationFinished, investigationStarted),
        proposal_ms: difference(audit('proposed'), investigationStarted),
        approval_execution_ms: difference(audit('simulated_execution'), audit('approved')),
        scenario_ms: difference(audit('simulated_execution'), run.created_at),
        simulator_ms: difference(run.finished_at, run.created_at),
        agents: detail.history.map(item => ({ role: item.role, status: item.status, duration_ms: item.duration_ms })),
        model: report.explanation.model ?? null, model_latency_ms: report.explanation.model_latency_ms ?? null,
        model_inference_ms: report.explanation.model_inference_ms ?? null,
      });
      if (!archiveReports.has(application)) {
        const { investigation, alerts, knowledge, explanation, severity, simulation_run_id } = finished;
        archiveReports.set(application, { incident_id: incident, application_ids: [application], simulation_run_id, severity,
          investigation, alerts, knowledge, explanation, response: { simulated: true, status: finished.response.status,
            actions: finished.response.actions }, audit: history.map(({ stage, actor_role, occurred_at }) => ({ stage, actor_role, occurred_at })) });
      }
      console.log(application + ' completed ' + mode + ' run ' + run.id);
    }
  }
  const controls = [];
  for (const [application] of applications) {
    const control = await runFixture(application, 'normal_activity', 81);
    assert.equal(control.alert_count, 0);
    assert.equal(control.incident_count, 0);
    controls.push({ application, run_id: control.id, events: control.events.length,
      alerts: control.alert_count, incidents: control.incident_count });
  }
  const prefix = mode === 'model_prioritized' ? 'live' : 'fallback';
  await mkdir(output, { recursive: true });
  if (!process.argv.includes('--metrics-only')) {
    const snapshot = await read(detector + '/simulations/datasets', {
      body: { run_ids: [...samples.map(item => item.run_id), ...controls.map(item => item.run_id)], include_live: false },
      status: 201,
    });
    assert.equal(snapshot.class_distribution.unlabeled, undefined);
    const zip = await request(detector + '/simulations/datasets/' + snapshot.dataset_id + '/export?format=jsonl');
    await writeFile(new URL('synthetic-' + prefix + '.zip', output), Buffer.from(await zip.arrayBuffer()));
    for (const [application, report] of archiveReports) {
      await writeFile(new URL('report-' + prefix + '-' + application + '.json', output), JSON.stringify(report, null, 2) + '\n');
    }
  }
  const describe = values => {
    if (!values.length) return { n: 0 };
    const ranked = values.toSorted((a, b) => a - b);
    const round = value => Math.round(value * 100) / 100;
    return { n: ranked.length, mean_ms: round(ranked.reduce((a, b) => a + b, 0) / ranked.length),
      p95_ms: round(ranked[Math.ceil(ranked.length * 0.95) - 1]) };
  };
  const metrics = {
    ingestion: describe(samples.flatMap(item => item.observed.map(event => event.ingest_ms))),
    collector_to_detector: describe(samples.flatMap(item => item.observed.map(event => event.queue_ms))),
    detection_processing: describe(samples.flatMap(item => item.observed.map(event => event.detection_ms))),
    mean_time_to_detect: describe(samples.map(item => item.detect_ms)),
    investigation: describe(samples.map(item => item.investigation_ms)),
    knowledge_retrieval: describe(samples.flatMap(item => item.agents.filter(stage => stage.role === 'knowledge').map(stage => stage.duration_ms))),
    live_model_roundtrip: describe(samples.flatMap(item => item.model_latency_ms ?? [])),
    live_model_generation: describe(samples.flatMap(item => item.model_inference_ms ?? [])),
    response_proposal: describe(samples.map(item => item.proposal_ms)),
    approval_to_simulated_execution: describe(samples.map(item => item.approval_execution_ms)),
    end_to_end: describe(samples.map(item => item.scenario_ms)),
    simulator_completion: describe(samples.map(item => item.simulator_ms)),
    agent_durations: Object.fromEntries(stages.map(role => [role, describe(samples.flatMap(item =>
      item.agents.filter(stage => stage.role === role).map(stage => stage.duration_ms)))])),
  };
  await writeFile(new URL('performance-' + prefix + '.json', output),
    JSON.stringify({ mode, collected_at: new Date().toISOString(), live_activity: liveChecks, controls, metrics, samples }, null, 2) + '\n');
  console.log(JSON.stringify(metrics, null, 2));
} finally {
  await request(gateway + '/auth/logout', { method: 'POST', token: reviewer });
}
