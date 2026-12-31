import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';

const registry = JSON.parse(readFileSync(new URL('../services/detection-engine/app/monitored_applications.json', import.meta.url), 'utf8'));
export function registeredIdentity(applicationId) {
  const application = registry.find(entry => entry.application_id === applicationId);
  if (!application) throw new Error('Application is missing from the SOC registry');
  return Object.freeze(application);
}
const outcomes = new Set(['success', 'invalid', 'denied', 'rate_limited', 'conflict', 'error']);

export function collectorEndpoint(base) {
  const url = new URL(base);
  if (url.protocol !== 'http:' || !['127.0.0.1', '[::1]'].includes(url.hostname)
      || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('AEGIS_COLLECTOR_URL must be a loopback HTTP origin');
  }
  return new URL('/api/v1/telemetry/events', url);
}

export function createApplicationTelemetry(db, { identity, operations, collector, send = fetch, log = console.log, timeout = 20000 }) {
  db.exec(`CREATE TABLE IF NOT EXISTS telemetry_outbox (
    sequence INTEGER PRIMARY KEY, body TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt INTEGER NOT NULL DEFAULT 0
  )`);
  const insert = db.prepare('INSERT INTO telemetry_outbox(body) VALUES (?)');
  const first = db.prepare('SELECT * FROM telemetry_outbox WHERE next_attempt <= ? ORDER BY sequence LIMIT 1');
  const remove = db.prepare('DELETE FROM telemetry_outbox WHERE sequence = ?');
  const retry = db.prepare('UPDATE telemetry_outbox SET attempts = ?, next_attempt = ? WHERE sequence = ?');
  const count = db.prepare('SELECT count(*) AS count FROM telemetry_outbox');
  let delivery;

  function record(operation, outcome) {
    if (!Object.hasOwn(operations, operation) || !outcomes.has(outcome)) throw new Error('Invalid telemetry classification');
    const event = {
      source_type: 'application', asset_id: identity.asset_id,
      payload: {
        occurrence_id: randomUUID(), timestamp: new Date().toISOString(),
        application_id: identity.application_id, environment: identity.environment,
        category: operations[operation], operation, outcome,
      },
    };
    insert.run(JSON.stringify(event));
    log(JSON.stringify({ type: 'application_event', asset_id: event.asset_id, ...event.payload }));
  }

  async function drain() {
    let row;
    while ((row = first.get(Date.now()))) {
      try {
        const result = await send(collector, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: row.body, signal: AbortSignal.timeout(timeout), redirect: 'error',
        });
        if (result.status !== 202) throw new Error('Unexpected collector status');
        const receipt = await result.json();
        if (receipt.accepted !== 1 || receipt.failed !== 0 || !receipt.event_ids?.[0]) {
          throw new Error('Collector did not acknowledge the event');
        }
        remove.run(row.sequence);
      } catch {
        const attempts = row.attempts + 1;
        retry.run(attempts, Date.now() + Math.min(60000, 1000 * 2 ** Math.min(attempts, 6)), row.sequence);
        log(JSON.stringify({ type: 'telemetry_delivery_retry', attempts }));
        break;
      }
    }
  }

  return {
    record,
    pending: () => count.get().count,
    flush() {
      delivery ??= drain().finally(() => { delivery = undefined; });
      return delivery;
    },
  };
}
