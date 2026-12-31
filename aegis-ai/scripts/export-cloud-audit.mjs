import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';

const incidentIdPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const eventIdPattern = /^[a-f0-9]{32}$/i;
const applicationIdPattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const timestampPattern = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/;
const requiredStages = ['proposed', 'pending_approval', 'approved', 'simulating', 'simulated_execution'];

function verifyTimestamp(value) {
  assert.ok(typeof value === 'string' && timestampPattern.test(value) && Number.isFinite(Date.parse(value)),
    'Audit evidence must have an explicit timezone and valid timestamp');
  return value;
}

function exportAudit(report) {
  const { incident_id, simulation_run_id, application_ids, investigation, alerts, response, audit } = report;
  assert.match(incident_id, incidentIdPattern, 'A persisted incident ID is required');
  assert.match(simulation_run_id, incidentIdPattern, 'A synthetic simulation run is required');
  assert.ok(Array.isArray(application_ids) && application_ids.length > 0 &&
    application_ids.every(id => typeof id === 'string' && id.length <= 63 && applicationIdPattern.test(id)),
    'A registered application ID is required');
  assert.ok(response?.simulated === true && response.status === 'completed' &&
    Array.isArray(response.actions) && response.actions.length > 0 && response.actions.every(action => action.simulated === true),
    'Only a completed simulated response may be exported');

  assert.ok(investigation?.timeline?.length > 0 && alerts?.length > 0, 'Incident evidence is required');
  const sourceEvents = new Map(investigation.timeline.map(event => {
    assert.match(event.id, eventIdPattern, 'Expected a normalized event ID');
    assert.equal(event.simulation_run_id, simulation_run_id, 'Timeline event is outside the synthetic run');
    assert.ok(application_ids.includes(event.application_id), 'Timeline event is outside the registered application scope');
    return [event.id, verifyTimestamp(event.timestamp)];
  }));
  const alertLinks = alerts.map(alert => {
    assert.match(alert.id, incidentIdPattern, 'Expected a persisted alert ID');
    assert.ok(sourceEvents.has(alert.event_id), 'Alert has no matching source event');
    assert.ok(application_ids.includes(alert.application_id), 'Alert is outside the registered application scope');
    return { alert_id: alert.id, source_event_id: alert.event_id };
  });

  assert.deepEqual(audit?.map(entry => entry.stage), requiredStages, 'Expected the complete approved simulation audit');
  let previousTime = -Infinity;
  const responseAudit = audit.map(entry => {
    const occurredAt = verifyTimestamp(entry.occurred_at);
    const currentTime = Date.parse(occurredAt);
    assert.ok(currentTime >= previousTime, 'Simulation audit is out of order');
    previousTime = currentTime;
    return { stage: entry.stage, occurred_at: occurredAt };
  });

  return {
    schema_version: 1,
    incident_id,
    simulation_run_id,
    application_ids,
    status: 'simulated_execution_completed',
    source_events: Array.from(sourceEvents, ([event_id, occurred_at]) => ({ event_id, occurred_at })),
    alerts: alertLinks,
    response_audit: responseAudit,
  };
}

const [inputPath, outputPath, ...extra] = process.argv.slice(2);
if (!inputPath || !outputPath || extra.length) {
  console.error('Usage: node scripts/export-cloud-audit.mjs <sanitized-incident-report.json> <new-audit-file.json>');
  process.exitCode = 2;
} else {
  try {
    const report = JSON.parse(await readFile(inputPath, 'utf8'));
    const audit = exportAudit(report);
    await writeFile(outputPath, JSON.stringify(audit, null, 2) + '\n', { flag: 'wx' });
    console.log('Verified local audit export for ' + audit.incident_id);
  } catch (error) {
    console.error('Audit export failed: ' + error.message);
    process.exitCode = 1;
  }
}

