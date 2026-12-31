import assert from 'node:assert/strict';
import { once } from 'node:events';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { createStore } from '../server.mjs';
import { collectorEndpoint, createTelemetry, identity } from '../telemetry.mjs';

const accepted = () => Response.json({ accepted: 1, failed: 0, event_ids: ['fixture-event'] }, { status: 202 });
const credentials = { email: 'mira@example.test', password: 'fictional-demo-passphrase' };

async function setup(t, options = {}) {
  const transmitted = [];
  const logs = [];
  const store = createStore({
    telemetryInterval: 0,
    send: async (url, request) => {
      transmitted.push({ url: String(url), event: JSON.parse(request.body) });
      return accepted();
    },
    log: value => logs.push(JSON.parse(value)),
    ...options,
  });
  store.server.listen(0, '127.0.0.1');
  await once(store.server, 'listening');
  t.after(() => store.close());
  const origin = `http://127.0.0.1:${store.server.address().port}`;
  let cookie;
  async function request(path, { method = 'GET', body, raw, headers = {} } = {}) {
    const response = await fetch(`${origin}${path}`, {
      method, headers: { ...((body !== undefined || raw !== undefined) ? { 'Content-Type': 'application/json' } : {}),
        ...(cookie ? { Cookie: cookie } : {}), ...headers },
      body: raw ?? (body === undefined ? undefined : JSON.stringify(body)),
    });
    const setCookie = response.headers.get('set-cookie');
    if (setCookie) cookie = setCookie.split(';')[0];
    return { status: response.status, data: await response.json(), setCookie };
  }
  const post = (path, body) => request(path, { method: 'POST', body });
  return { request, post, store, transmitted, logs };
}

test('catalog, registration, login, cart, checkout and logout emit only allowlisted telemetry', async t => {
  const { request, post, store, transmitted, logs } = await setup(t);
  const health = await request('/health');
  assert.equal(health.data.asset_id, 'aegis-demo-store-local');
  assert.equal(health.data.application_id, 'aegis-demo-store');
  const { products } = (await request('/api/products')).data;
  assert.equal(products.length, 4);
  assert.equal((await post('/api/register', credentials)).status, 201);
  const login = await post('/api/login', credentials);
  assert.equal(login.status, 200);
  assert.match(login.setCookie, /HttpOnly; SameSite=Strict/);
  const { id, cents } = products[0];
  const updated = await request('/api/cart', { method: 'PUT', body: { productId: id, quantity: 2 } });
  assert.equal(updated.data.totalCents, cents * 2);
  const order = await post('/api/orders', {});
  assert.equal(order.status, 201);
  assert.equal(order.data.totalCents, cents * 2);
  assert.deepEqual((await request('/api/cart')).data.lines, []);
  assert.equal((await post('/api/orders', {})).status, 409);
  assert.equal((await post('/api/logout', {})).status, 200);
  assert.equal((await request('/api/cart')).status, 401);
  await store.telemetry.flush();
  assert.equal(store.telemetry.pending(), 0);
  assert.deepEqual(transmitted.map(({ event }) => event.payload.operation), [
    'catalog_view', 'register', 'login', 'cart_update', 'order_place', 'order_place', 'logout',
  ]);
  const ids = new Set(transmitted.map(({ event }) => event.payload.occurrence_id));
  assert.equal(ids.size, transmitted.length);
  for (const { event, url } of transmitted) {
    assert.equal(url, 'http://127.0.0.1:18002/api/v1/telemetry/events');
    assert.equal(event.source_type, 'application');
    assert.equal(event.asset_id, identity.asset_id);
    assert.equal(event.payload.application_id, identity.application_id);
    assert.equal(event.payload.environment, 'local-lab');
    assert.ok(Number.isFinite(Date.parse(event.payload.timestamp)));
    assert.deepEqual(Object.keys(event.payload).sort(), [
      'application_id', 'category', 'environment', 'occurrence_id', 'operation', 'outcome', 'timestamp',
    ]);
  }
  for (const forbidden of [credentials.email, credentials.password, login.setCookie.match(/field_session=([^;]+)/)[1], order.data.id]) {
    assert.ok(!JSON.stringify({ transmitted, logs }).includes(forbidden));
  }
});

test('rejects invalid input, cross-origin mutations and checkout fields; blocks protected routes without a session', async t => {
  const { request, post } = await setup(t);
  assert.equal((await post('/api/register', { ...credentials, email: 'demo@invalid.test' })).status, 400);
  assert.equal((await post('/api/register', { ...credentials, password: 'short' })).status, 400);
  assert.equal((await request('/api/login', { method: 'POST', raw: '{' })).status, 400);
  assert.equal((await request('/api/login', { method: 'POST', raw: ' '.repeat(8193) })).status, 413);
  assert.equal((await request('/api/login', { method: 'POST', body: credentials, headers: { Origin: 'http://127.0.0.1:1' } })).status, 403);
  assert.equal((await post('/api/orders', {})).status, 401);
  assert.equal((await post('/api/register', credentials)).status, 201);
  assert.equal((await post('/api/register', credentials)).status, 409);
  assert.equal((await post('/api/login', credentials)).status, 200);
  assert.equal((await request('/api/cart', { method: 'PUT', body: { productId: 'unknown', quantity: 1 } })).status, 400);
  assert.equal((await request('/api/cart', { method: 'PUT', body: { productId: 'ridge-bottle', quantity: 1.5 } })).status, 400);
  assert.equal((await post('/api/orders', { unsupportedField: 'privacy-fixture' })).status, 400);
});

test('five controlled denied fixtures are followed by a rate-limited sign-in', async t => {
  let time = Date.now();
  const { post, store, transmitted } = await setup(t, { now: () => time });
  const fixture = { email: 'qa@example.test', password: 'fixture-invalid-password' };
  for (let attempt = 0; attempt < 5; attempt++) assert.equal((await post('/api/login', fixture)).status, 401);
  assert.equal((await post('/api/login', fixture)).status, 429);
  time += 61000;
  assert.equal((await post('/api/login', fixture)).status, 401);
  await store.telemetry.flush();
  assert.equal(transmitted.at(-2).event.payload.outcome, 'rate_limited');
  assert.equal(transmitted.at(-1).event.payload.outcome, 'denied');
});

test('the storefront succeeds when the collector is unavailable and keeps events queued', async t => {
  const { request, store, logs } = await setup(t, { send: async () => { throw new Error('private-upstream-detail'); } });
  assert.equal((await request('/api/products')).status, 200);
  await store.telemetry.flush();
  assert.equal(store.telemetry.pending(), 1);
  assert.deepEqual(logs.at(-1), { type: 'telemetry_delivery_retry', attempts: 1 });
  assert.ok(!JSON.stringify(logs).includes('private-upstream-detail'));
});

test('failed acknowledgments retain a stable event for a serial retry after reopening the outbox', async () => {
  const db = new DatabaseSync(':memory:');
  const bodies = [];
  const create = send => createTelemetry(db, { collector: collectorEndpoint('http://127.0.0.1:18002'), send, log() {} });
  try {
    const initial = create(async (url, request) => {
      bodies.push(request.body);
      return Response.json({ accepted: 0, failed: 1, event_ids: [] }, { status: 202 });
    });
    initial.record('order_place', 'success');
    await Promise.all([initial.flush(), initial.flush()]);
    assert.equal(initial.pending(), 1);
    assert.equal(bodies.length, 1);
    db.exec('UPDATE telemetry_outbox SET next_attempt = 0');
    const resumed = create(async (url, request) => { bodies.push(request.body); return accepted(); });
    await resumed.flush();
    assert.equal(resumed.pending(), 0);
    assert.equal(bodies.length, 2);
    assert.equal(bodies[0], bodies[1]);
  } finally { db.close(); }
});

test('collector configuration refuses non-loopback, credentials, and redirectable path settings', () => {
  for (const address of ['http://example.test', 'http://user@127.0.0.1', 'http://127.0.0.1/other', 'https://127.0.0.1']) {
    assert.throws(() => collectorEndpoint(address), /loopback HTTP origin/);
  }
});
