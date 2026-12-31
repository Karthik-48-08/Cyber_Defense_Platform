import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';

const collector = 'http://127.0.0.1:18002/api/v1';
const detection = 'http://127.0.0.1:18004/api/v1';
const orchestrator = 'http://127.0.0.1:18005/api/v1';
const asset = `synthetic-${randomUUID()}`;
const authEvent = (outcome, suffix) => ({
  source_type: 'auth',
  asset_id: asset,
  payload: {
    timestamp: new Date().toISOString(),
    hostname: 'smoke-test.invalid',
    host_ip: '192.0.2.20',
    source_ip: '198.51.100.42',
    username: `synthetic-user-${suffix}`,
    outcome,
  },
});

async function request(url, method = 'GET', body, expectedStatus) {
  const response = await fetch(url, {
    method,
    signal: AbortSignal.timeout(45000),
    ...(body === undefined ? {} : {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });
  const data = await response.json();
  assert.ok(expectedStatus ? response.status === expectedStatus : response.ok,
    `${method} ${url} returned ${response.status}: ${JSON.stringify(data)}`);
  return data;
}

async function waitFor(read, matches, description) {
  for (let attempt = 0; attempt < 45; attempt++) {
    const value = await read();
    if (matches(value)) return value;
    await delay(1000);
  }
  throw new Error(`Timed out waiting for ${description}`);
}

const single = await request(`${collector}/telemetry/events`, 'POST', authEvent('failure', 'one'), 202);
const batch = await request(`${collector}/telemetry/events/batch`, 'POST', {
  // These events share a Kafka partition. The second alert confirms detection has passed the control.
  events: [authEvent('success', 'control'), authEvent('failure', 'two')],
}, 202);
assert.equal(single.accepted, 1);
assert.equal(batch.accepted, 2);
assert.equal(batch.failed + single.failed, 0);
const [firstId, controlId, secondId] = [...single.event_ids, ...batch.event_ids];
await waitFor(() => request(`${collector}/telemetry/search?event_type=auth`),
  result => [firstId, secondId, controlId].every(id => result.events.some(event => event.event_id === id)),
  'all three events in Elasticsearch');

const readAlerts = () => request(`${detection}/alerts?asset_id=${asset}`);
await waitFor(readAlerts, alerts => alerts.some(alert => alert.source_event_id === firstId)
  && alerts.some(alert => alert.source_event_id === secondId), 'both synthetic alerts');
const correlated = await waitFor(readAlerts, alerts => alerts.find(alert => alert.source_event_id === secondId)?.incident_id,
  'correlated incident');
assert.ok(correlated.every(alert => alert.source_event_id !== controlId));
const incidentId = correlated.find(alert => alert.source_event_id === secondId).incident_id;
const incident = await request(`${detection}/incidents/${incidentId}`);
assert.ok(incident.affected_assets.includes(asset));
const { tasks } = await waitFor(() => request(`${orchestrator}/tasks?status=pending_approval&page_size=100`),
  result => result.tasks.some(task => task.incident_id === incidentId), 'response task awaiting approval');
const task = tasks.find(task => task.incident_id === incidentId);
assert.ok(task.playbook_steps.some(step => step.action_type === 'block_ip'));
await request(`${orchestrator}/tasks/${task.id}/execute`, 'POST', undefined, 401);
assert.deepEqual(await request(`${orchestrator}/tasks/${task.id}/actions`), []);

if (process.env.AEGIS_SMOKE_DASHBOARD === '1') {
  const dashboard = 'http://127.0.0.1:13000';
  const page = await fetch(dashboard, { signal: AbortSignal.timeout(120000) });
  assert.equal(page.status, 200);
  assert.match(await page.text(), /SOC Dashboard/);
  const api = `${dashboard}/api/detection/api/v1`;
  const agent = `${dashboard}/api/orchestrator`;
  const [alerts, dashboardIncident, stats, agentStats, result] = await Promise.all([
    request(`${api}/alerts?asset_id=${asset}`),
    request(`${api}/incidents/${incidentId}`),
    request(`${api}/stats`),
    request(`${agent}/stats`),
    request(`${agent}/api/v1/tasks?status=pending_approval&page_size=100`),
  ]);
  assert.ok(alerts.some(alert => alert.source_event_id === firstId));
  assert.equal(dashboardIncident.id, incidentId);
  assert.ok(stats.total_alerts >= 2 && stats.total_incidents >= 1);
  assert.ok(agentStats.pending_approval_count >= 1);
  assert.ok(result.tasks.some(pending => pending.id === task.id));
}

console.log(`Verified telemetry indexing, alert creation, correlation, and approval gate for ${asset}.`);
if (process.env.AEGIS_SMOKE_DASHBOARD === '1') console.log('Verified the SOC dashboard and both API proxies.');
