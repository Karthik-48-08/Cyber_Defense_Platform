import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { createPortal, identity } from '../server.mjs';
import { employees, loadDemoPasswords } from '../accounts.mjs';
import { registeredIdentity } from '../../shared/application-telemetry.mjs';

const fixed = Date.parse('2027-01-01T00:00:00Z');
const passwords = Object.fromEntries(employees.map(({ email }, index) => [email, `private-unit-fixture-${index}`]));
const future = { startDate: '2027-01-03', endDate: '2027-01-05' };

async function setup(t, options = {}) {
  const transmitted = [];
  const logs = [];
  const portal = await createPortal({ passwords, now: () => fixed, telemetryInterval: 0, log: text => logs.push(JSON.parse(text)),
    send: async (url, request) => {
      transmitted.push(JSON.parse(request.body));
      return Response.json({ accepted: 1, failed: 0, event_ids: ['fixture'] }, { status: 202 });
    }, ...options });
  portal.server.listen(0, '127.0.0.1');
  await once(portal.server, 'listening');
  t.after(() => portal.close());
  const base = `http://127.0.0.1:${portal.server.address().port}`;
  function client() {
    let cookie;
    return async function call(path, { method = 'GET', body, headers = {}, raw } = {}) {
      const response = await fetch(base + path, { method,
        headers: { ...(cookie ? { Cookie: cookie } : {}),
          ...(body !== undefined || raw !== undefined ? { 'Content-Type': 'application/json' } : {}), ...headers },
        body: raw ?? (body === undefined ? undefined : JSON.stringify(body)) });
      const setCookie = response.headers.get('set-cookie');
      if (setCookie) cookie = setCookie.split(';', 1)[0];
      return { status: response.status, data: await response.json(), setCookie };
    };
  }
  return { portal, client, logs, transmitted };
}

const post = body => ({ method: 'POST', body });
const login = (client, employee) => client('/api/login', post({ email: employee.email, password: passwords[employee.email] }));

test('employee and admin sessions enforce ownership and role boundaries', async t => {
  const { client } = await setup(t);
  const staff = client();
  const admin = client();
  const anotherEmployee = client();
  assert.equal((await staff('/api/profile')).status, 401);
  const signedIn = await login(staff, employees[0]);
  assert.equal(signedIn.data.user.role, 'employee');
  assert.ok(/^employee_session=.*HttpOnly; SameSite=Strict/.test(signedIn.setCookie));
  assert.equal((await staff('/api/profile')).data.user.id, employees[0].id);
  const directory = (await staff('/api/directory')).data;
  assert.equal(directory.departments.length, 3);
  assert.ok(directory.employees.every(entry => !entry.email && !entry.role));
  const created = await staff('/api/leave', post(future));
  assert.equal(created.status, 201);
  const decision = `/api/admin/leave/${created.data.id}/decision`;
  assert.equal((await staff('/api/admin/leave')).status, 403);
  assert.equal((await staff(decision, post({ decision: 'approved' }))).status, 403);
  assert.equal((await login(anotherEmployee, employees[2])).status, 200);
  assert.deepEqual((await anotherEmployee('/api/leave')).data.requests, []);
  assert.equal((await login(admin, employees[1])).data.user.role, 'admin');
  assert.equal((await admin('/api/admin/leave')).data.requests[0].state, 'pending');
  assert.equal((await admin(decision, post({ decision: 'approved' }))).data.state, 'approved');
  assert.equal((await admin(decision, post({ decision: 'declined' }))).status, 409);
  assert.equal((await staff('/api/leave')).data.requests[0].state, 'approved');
  assert.equal((await staff('/api/logout', post({}))).status, 200);
  assert.equal((await staff('/api/profile')).status, 401);
});

test('validates dates, payloads and origin while keeping storefront sessions separate', async t => {
  const { client } = await setup(t);
  const staff = client();
  assert.equal((await staff('/api/session', { headers: { Cookie: `field_session=${'a'.repeat(43)}` } })).data.user, null);
  assert.equal((await staff('/api/login', post({ email: 'external@example.invalid', password: passwords[employees[0].email] }))).status, 400);
  assert.equal((await staff('/api/login', { ...post({}), headers: { Origin: 'http://127.0.0.1:1' } })).status, 403);
  assert.equal((await staff('/api/login', { method: 'POST', raw: '{' })).status, 400);
  assert.equal((await staff('/api/login', { method: 'POST', raw: ' '.repeat(4097) })).status, 413);
  assert.equal((await login(staff, employees[0])).status, 200);
  for (const body of [{ ...future, endDate: '2027-02-30' }, { startDate: '2026-12-30', endDate: future.endDate },
    { ...future, endDate: '2027-03-01' }, { ...future, privateNote: 'fixture' }]) {
    assert.equal((await staff('/api/leave', post(body))).status, 400);
  }
});

test('structured events preserve identity and redact credentials and employee records', async t => {
  const { client, portal, transmitted, logs } = await setup(t);
  const staff = client();
  const { data, setCookie } = await login(staff, employees[0]);
  await staff('/api/profile');
  await staff('/api/directory');
  const leave = await staff('/api/leave', post(future));
  await staff(`/api/admin/leave/${leave.data.id}/decision`, post({ decision: 'approved' }));
  await portal.telemetry.flush();
  assert.equal(portal.telemetry.pending(), 0);
  assert.equal(new Set(transmitted.map(event => event.payload.occurrence_id)).size, 5);
  const denied = transmitted.at(-1);
  assert.equal(denied.asset_id, identity.asset_id);
  assert.equal(denied.payload.application_id, identity.application_id);
  assert.notEqual(denied.asset_id, registeredIdentity('aegis-demo-store').asset_id);
  assert.equal(denied.payload.category, 'authorization');
  assert.equal(denied.payload.outcome, 'denied');
  assert.ok(Number.isFinite(Date.parse(denied.payload.timestamp)));
  const captured = JSON.stringify({ transmitted, logs });
  for (const value of [data.user.name, data.user.email, data.user.id, passwords[data.user.email],
    setCookie.match(/employee_session=([^;]+)/)[1], leave.data.id, future.startDate]) {
    assert.ok(!captured.includes(value));
  }
});

test('downstream failures keep the portal available and application telemetry queued', async t => {
  const { client, portal, logs } = await setup(t, { send: async () => { throw new Error('private retry detail'); } });
  const staff = client();
  assert.equal((await login(staff, employees[0])).status, 200);
  await portal.telemetry.flush();
  assert.equal(portal.telemetry.pending(), 1);
  assert.deepEqual(logs.at(-1), { type: 'telemetry_delivery_retry', attempts: 1 });
  assert.ok(!JSON.stringify(logs).includes('private retry detail'));
});

test('creates local demo account material once and reuses it without printing values', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'aegis-employee-accounts-'));
  const file = join(directory, 'demo-accounts.json');
  const database = join(directory, 'portal.sqlite');
  const initial = await loadDemoPasswords(file, database);
  assert.equal(Object.keys(initial).length, employees.length);
  assert.ok(JSON.stringify(initial) === JSON.stringify(JSON.parse(await readFile(file, 'utf8'))));
  assert.ok(JSON.stringify(initial) === JSON.stringify(await loadDemoPasswords(file, database)));
});
