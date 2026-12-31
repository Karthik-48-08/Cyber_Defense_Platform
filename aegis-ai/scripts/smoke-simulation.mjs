import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const soc = 'http://127.0.0.1:13000';
const detection = `${soc}/api/detection/api/v1`;
const simulations = `${detection}/simulations`;
const collector = 'http://127.0.0.1:18002/api/v1/telemetry/events';
const scenarios = ['authentication_anomaly', 'normal_activity', 'denied_access', 'abnormal_traffic', 'suspicious_data_access'];
const targets = ['aegis-demo-store', 'aegis-employee-portal'];
const runs = [];

async function request(url, { body, status = 200, timeout = 45000 } = {}) {
  const response = await fetch(url, {
    signal: AbortSignal.timeout(timeout),
    ...(body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  assert.equal(response.status, status, `${body === undefined ? 'GET' : 'POST'} ${url}`);
  return response.json();
}

async function waitFor(load, test, description) {
  for (let check = 0; check < 75; check++) {
    const value = await load();
    if (test(value)) return value;
    await delay(1000);
  }
  throw new Error(`Timed out waiting for ${description}`);
}

const config = await request(`${simulations}/config`);
assert.ok(config.enabled, 'Start the isolated Compose profile with AEGIS_SIMULATION_LAB=1');
assert.deepEqual(config.targets.map(target => target.application_id).sort(), [...targets].sort());
assert.equal(config.scenarios.length, scenarios.length);
await request(`${simulations}/runs`, { body: { application_id: 'unregistered', scenario: 'normal_activity' }, status: 422 });
await request(`${simulations}/runs`, { body: { application_id: targets[0], scenario: 'normal_activity', url: 'http://example.invalid' }, status: 422 });

let replay;
for (const application_id of targets) {
  for (const scenario of scenarios) {
    const start = await request(`${simulations}/runs`, { body: { application_id, scenario, seed: 271 }, status: 202 });
    assert.equal(start.status, 'queued');
    const run = await waitFor(() => request(`${simulations}/runs/${start.id}`),
      value => !['queued', 'running'].includes(value.status), `${application_id}/${scenario}`);
    assert.equal(run.status, 'completed', `${application_id}/${scenario} ${run.error ?? ''}`);
    assert.equal(run.generated_count, 4);
    assert.equal(run.accepted_count, 4);
    assert.equal(run.processed_count, 4);
    const normal = scenario === 'normal_activity';
    assert.equal(run.alert_count, normal ? 0 : 2);
    assert.equal(run.incident_count, normal ? 0 : 1);
    assert.equal(new Set(run.events.map(event => event.occurrence_id)).size, 4);
    const parameters = new URLSearchParams({ simulation_run_id: run.id, asset_id: run.asset_id, event_type: 'application' });
    const logs = await waitFor(() => request(`${soc}/api/monitored-events?${parameters}`),
      data => data.events.length >= run.generated_count, `searchable telemetry for ${run.id}`);
    assert.equal(logs.events.length, 4);
    for (const event of run.events) {
      const found = logs.events.find(log => log.event_id === event.event_id);
      assert.ok(found && event.processed);
      assert.equal(found.occurrence_id, event.occurrence_id);
      assert.equal(found.simulation_run_id, run.id);
      assert.equal(found.application_id, application_id);
      assert.equal(found.asset_id, run.asset_id);
      assert.equal(Date.parse(found['@timestamp']), Date.parse(event.timestamp));
      assert.ok(!('expected_class' in found) && !('scenario' in found) && !('seed' in found));
    }
    for (const alert of run.alerts) assert.ok(run.events.some(event => event.event_id === alert.event_id));
    if (!normal) {
      const incidents = await request(`${detection}/incidents?${parameters}`);
      const alerts = await request(`${detection}/alerts?${parameters}`);
      assert.equal(alerts.length, 2);
      assert.equal(incidents.length, 1);
      assert.ok(incidents[0].affected_assets.includes(run.asset_id));
      assert.ok(alerts.every(alert => alert.evidence.simulation_run_id === run.id && alert.incident_id === incidents[0].id));
      const tasks = await waitFor(() => request(`${soc}/api/orchestrator/api/v1/tasks?incident_id=${incidents[0].id}`),
        data => data.tasks.length > 0, `agent task for ${run.id}`);
      assert.ok(tasks.tasks.every(task => task.incident_id === incidents[0].id));
    }
    if (application_id === targets[0] && scenario === 'authentication_anomaly') {
      const event = run.events.find(item => item.event_id === run.alerts[0].event_id);
      const { event_id, processed, detection_timing, ...payload } = event;
      await request(`${detection}/events/analyze`, { body: { ...payload, asset_id: run.asset_id }, status: 422 });
      for (let delivery = 0; delivery < 2; delivery++) {
        const receipt = await request(collector, { body: { source_type: 'application', asset_id: run.asset_id, payload }, status: 202 });
        assert.deepEqual(receipt.event_ids, [event_id]);
      }
      replay = run;
    }
    if (application_id === targets[0] && normal) {
      const status = await request(`${simulations}/runs/${replay.id}`);
      assert.equal(status.processed_count, 4);
      assert.equal(status.alert_count, 2);
      assert.equal(status.incident_count, 1);
      const replayed = await request(`${soc}/api/monitored-events?simulation_run_id=${replay.id}&event_type=application`);
      assert.equal(replayed.events.length, 4);
    }
    runs.push(run);
    console.log(`${application_id} ${scenario}: ${run.processed_count} processed, ${run.alert_count} alerts, ${run.incident_count} incidents`);
  }
}

const dataset = await request('http://127.0.0.1:18004/api/v1/simulations/datasets', {
  body: { run_ids: runs.map(run => run.id), include_live: true }, status: 201, timeout: 90000,
});
assert.equal(dataset.class_distribution.normal, 24);
for (const scenario of scenarios.filter(item => item !== 'normal_activity')) assert.equal(dataset.class_distribution[scenario], 4);
assert.ok(dataset.class_distribution.unlabeled > 0);
assert.equal(dataset.samples, Object.values(dataset.class_distribution).reduce((sum, count) => sum + count, 0));
for (const format of ['jsonl', 'csv']) {
  const response = await fetch(`${simulations}/datasets/${dataset.dataset_id}/export?format=${format}`, { signal: AbortSignal.timeout(45000) });
  assert.equal(response.status, 200);
  assert.match(response.headers.get('content-disposition'), new RegExp(`${format}\\.zip`));
  const zip = Buffer.from(await response.arrayBuffer());
  assert.equal(zip.subarray(0, 2).toString(), 'PK');
  for (const member of [`events.${format}`, `labels.${format}`, 'schema.json', 'manifest.json']) assert.ok(zip.includes(member));
}
console.log(`Verified dataset ${dataset.dataset_id} with ${dataset.samples} rows: ${JSON.stringify(dataset.class_distribution)}.`);
