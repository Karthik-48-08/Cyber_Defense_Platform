import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { identity } from '../monitored-store/telemetry.mjs';

const store = 'http://127.0.0.1:13010';
const collector = 'http://127.0.0.1:18002/api/v1';
const detection = 'http://127.0.0.1:18004/api/v1';
const dashboard = 'http://127.0.0.1:13000';
const asset = encodeURIComponent(identity.asset_id);
const ruleId = '4d2fc9e7-836a-4ac1-94e5-4d0076f0c8b1';
let cookie = '';

async function call(url, { method = 'GET', body, status = 200, authenticated = false } = {}) {
  const response = await fetch(url, {
    method, signal: AbortSignal.timeout(45000),
    headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(authenticated && cookie ? { Cookie: cookie } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  assert.equal(response.status, status, `${method} ${url}`);
  if (authenticated && response.headers.has('set-cookie')) cookie = response.headers.get('set-cookie').split(';', 1)[0];
  return response.json();
}

async function poll(read, predicate, description) {
  for (let attempt = 0; attempt < 55; attempt++) {
    const data = await read();
    if (predicate(data)) return data;
    await delay(1000);
  }
  throw new Error(`Timed out waiting for ${description}`);
}

const eventsQuery = `asset_id=${asset}&event_type=application&size=100`;
const readEvents = () => call(`${collector}/telemetry/search?${eventsQuery}`);
const fixtureStart = Date.now();
const baseline = new Set((await readEvents()).events.map(event => event.event_id));
const freshEvents = result => result.events.filter(event => !baseline.has(event.event_id) && Date.parse(event['@timestamp']) >= fixtureStart);
const health = await call(`${store}/health`);
assert.equal(health.asset_id, identity.asset_id);
assert.equal(health.application_id, identity.application_id);

const { products } = await call(`${store}/api/products`);
const fixture = { email: `shopper-${randomUUID()}@example.test`, password: `Demo-${randomUUID()}` };
await call(`${store}/api/register`, { method: 'POST', body: fixture, status: 201 });
await call(`${store}/api/login`, { method: 'POST', body: fixture, authenticated: true });
assert.ok(cookie.startsWith('field_session='));
const cart = await call(`${store}/api/cart`, { method: 'PUT', body: { productId: products[0].id, quantity: 2 }, authenticated: true });
assert.equal(cart.totalCents, products[0].cents * 2);
const order = await call(`${store}/api/orders`, { method: 'POST', body: {}, authenticated: true, status: 201 });
assert.equal(order.totalCents, cart.totalCents);
const empty = await call(`${store}/api/cart`, { authenticated: true });
assert.deepEqual(empty.lines, []);
await call(`${store}/api/logout`, { method: 'POST', body: {}, authenticated: true });

const deniedFixture = { email: `qa-${randomUUID()}@example.test`, password: 'fictional-invalid-credential' };
for (let attempt = 0; attempt < 5; attempt++) {
  await call(`${store}/api/login`, { method: 'POST', body: deniedFixture, status: 401 });
}
await call(`${store}/api/login`, { method: 'POST', body: deniedFixture, status: 429 });

const operationNames = ['catalog_view', 'register', 'login', 'cart_update', 'order_place', 'logout'];
const indexed = await poll(readEvents, result => {
  const fresh = freshEvents(result);
  return operationNames.every(name => fresh.some(event => event.operation === name && event.outcome === 'success'))
    && fresh.filter(event => event.operation === 'login' && event.outcome === 'denied').length >= 5
    && fresh.some(event => event.operation === 'login' && event.outcome === 'rate_limited');
}, 'normalized storefront events in Elasticsearch');
const events = freshEvents(indexed);
for (const event of events) {
  assert.equal(event.asset_id, identity.asset_id);
  assert.equal(event.application_id, identity.application_id);
  assert.equal(event.environment, identity.environment);
  assert.ok(event.occurrence_id && event.category && event['@timestamp']);
}
const serialized = JSON.stringify(events);
for (const value of [fixture.email, fixture.password, deniedFixture.email, deniedFixture.password, order.id]) {
  assert.ok(!serialized.includes(value), 'Private application values must be excluded from telemetry');
}

const throttled = events.find(event => event.operation === 'login' && event.outcome === 'rate_limited');
const matchingAlert = alerts => alerts.find(alert => alert.rule_id === ruleId && alert.source_event_id === throttled.event_id);
const alerts = await poll(() => call(`${detection}/alerts?asset_id=${asset}`), matchingAlert, 'a Sigma alert for the indexed throttle event');
const alert = matchingAlert(alerts);
assert.equal(alert.evidence.occurrence_id, throttled.occurrence_id);
assert.equal(alert.evidence.application_id, identity.application_id);
const controlIds = new Set(events.filter(event => event.event_id !== throttled.event_id).map(event => event.event_id));
assert.ok(!alerts.some(result => result.rule_id === ruleId && controlIds.has(result.source_event_id)));

const [registry, socAlerts, socEvents] = await Promise.all([
  call(`${dashboard}/api/detection/api/v1/monitored-applications`),
  call(`${dashboard}/api/detection/api/v1/alerts?asset_id=${asset}`),
  call(`${dashboard}/api/monitored-events?${eventsQuery}`),
]);
const registration = registry.find(app => app.application_id === identity.application_id);
assert.equal(registration?.name, 'Field Supply');
assert.equal(registration?.asset_id, identity.asset_id);
assert.ok(registration?.alert_count >= 1);
assert.ok(socAlerts.some(result => result.id === alert.id));
assert.ok(socEvents.events.some(event => event.event_id === throttled.event_id));
const page = await fetch(dashboard, { signal: AbortSignal.timeout(120000) });
assert.equal(page.status, 200);
assert.match(await page.text(), /SOC Dashboard/);
console.log(`Verified ${events.length} storefront events, the Sigma alert ${alert.id}, and the SOC registration for ${identity.asset_id}.`);
