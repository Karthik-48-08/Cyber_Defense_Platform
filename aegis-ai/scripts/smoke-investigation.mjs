import assert from 'node:assert/strict';
import { setTimeout as wait } from 'node:timers/promises';

const soc = 'http://127.0.0.1:13000';
const detection = `${soc}/api/detection/api/v1`;
const agent = 'http://127.0.0.1:18005/api/v1';
const simulations = `${detection}/simulations`;
const targets = [
  ['aegis-demo-store', 'authentication_anomaly', 'auth-review-v1'],
  ['aegis-employee-portal', 'suspicious_data_access', 'data-review-v1'],
];

async function request(url, { body, method, status = 200 } = {}) {
  const response = await fetch(url, { signal: AbortSignal.timeout(90_000), method: method ?? (body ? 'POST' : 'GET'),
    headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body && JSON.stringify(body) });
  if (response.status !== status) {
    throw Object.assign(new Error(`${url} returned HTTP ${response.status}`), { status: response.status });
  }
  return response;
}
const read = async (...args) => (await request(...args)).json();
async function until(load, ready, message) {
  const deadline = performance.now() + 110_000;
  while (performance.now() < deadline) {
    try {
      const value = await load();
      if (ready(value)) return value;
    } catch (error) {
      if (!([404, 502, 503, 504].includes(error.status) || error.name === 'TimeoutError')) throw error;
    }
    await wait(1000);
  }
  throw new Error(message);
}

for (const [application_id, scenario, expected] of targets) {
  const initial = await read(`${simulations}/runs`, { body: { application_id, scenario, seed: 63 }, status: 202 });
  const run = await until(() => read(`${simulations}/runs/${initial.id}`), value => value.status === 'completed', 'simulation not completed');
  assert.equal(run.incident_count, 1);
  const incident = run.incidents[0].id;
  const workflow = await until(() => read(`${agent}/investigations/${incident}`),
    row => ['degraded', 'completed', 'failed'].includes(row.status), 'investigation did not finish');
  const report = await read(`${agent}/investigations/${incident}/report`);
  assert.equal(workflow.incident_id, incident);
  assert.equal(workflow.history.filter(step => step.status === 'completed').length, 8, JSON.stringify(report.limitations));
  assert.equal(report.simulation_run_id, run.id);
  assert.deepEqual(report.application_ids, [application_id]);
  assert.equal(report.investigation.timeline.length, 4);
  assert.equal(report.alerts.length, 2);
  for (const event of report.investigation.timeline) {
    const persisted = run.events.find(row => row.event_id === event.id);
    assert.equal(persisted.occurrence_id, event.occurrence_id);
    assert.equal(Date.parse(persisted.timestamp), Date.parse(event.timestamp));
    assert.equal(event.application_id, application_id);
  }
  assert.ok(report.investigation.timeline.every((event, index, rows) => !index || Date.parse(rows[index - 1].timestamp) <= Date.parse(event.timestamp)));
  const relevant = report.knowledge.find(item => item.id === expected);
  assert.ok(relevant);
  const citation = await read(`${soc}/api/orchestrator${relevant.source}`);
  assert.equal(citation.id, expected);
  assert.equal(citation.excerpt, relevant.excerpt);
  assert.ok(report.shadow_scores.some(score => report.alerts.some(alert => alert.event_id === score.event_id)));
  assert.ok(report.explanation.findings.every(finding =>
    report.alerts.some(alert => alert.id === finding.alert_id && alert.event_id === finding.event_id)));
  assert.equal(report.response.status, 'pending_approval');
  assert.equal(report.response.simulated, true);
  assert.deepEqual(report.response.actions, []);
  await request(`${agent}/tasks/${report.response.task_id}/execute`, { method: 'POST', status: 401 });
  const exported = await request(`${agent}/investigations/${incident}/report?download=true`);
  assert.match(exported.headers.get('content-disposition'), /attachment/);
  assert.equal((await exported.json()).incident_id, incident);
  const [event] = run.events;
  const payload = Object.fromEntries(Object.entries(event).filter(([name]) => !['processed', 'event_id', 'detection_timing'].includes(name)));
  await request('http://127.0.0.1:18002/api/v1/telemetry/events', { status: 202,
    body: { source_type: 'application', asset_id: run.asset_id, payload } });
  const normal = await read(`${simulations}/runs`, { body: { application_id, scenario: 'normal_activity', seed: 63 }, status: 202 });
  const control = await until(() => read(`${simulations}/runs/${normal.id}`), value => value.status === 'completed', 'control not completed');
  assert.equal(control.incident_count, 0);
  assert.equal((await read(`${agent}/investigations/${incident}`)).generation, 1);
  assert.equal((await read(`${agent}/tasks?incident_id=${incident}`)).total, 1);
  console.log(`${application_id} · investigation ${incident} · 8 recorded stages · citation ${expected} · response awaiting approval`);
}
