import { createHash, randomBytes, randomUUID, scrypt, timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';
import { mkdir, readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { collectorEndpoint, createApplicationTelemetry, registeredIdentity } from '../shared/application-telemetry.mjs';
import { employees, loadDemoPasswords } from './accounts.mjs';

export const identity = registeredIdentity('aegis-employee-portal');
const operations = Object.freeze({
  login: 'authentication', logout: 'authentication', profile_view: 'profile',
  directory_view: 'directory', leave_list: 'leave', leave_request: 'leave',
  leave_review: 'authorization', leave_decide: 'authorization',
});
const derive = promisify(scrypt);
const dummySalt = randomBytes(16);
const dummyHash = randomBytes(64);
const SESSION_AGE = 12 * 60 * 60;
const headersFor = () => ({
  'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store',
  'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
  'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
});
const files = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/portal.css', ['portal.css', 'text/css; charset=utf-8']],
  ['/portal.js', ['portal.js', 'text/javascript; charset=utf-8']],
]);

class PortalError extends Error {
  constructor(status, message, outcome = 'invalid') {
    super(message);
    this.status = status;
    this.outcome = outcome;
  }
}

async function readBody(req, allowed) {
  if (req.headers['content-type']?.split(';')[0].trim() !== 'application/json') {
    throw new PortalError(415, 'Send a JSON request.');
  }
  let size = 0;
  const chunks = [];
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > 4096) throw new PortalError(413, 'The request is too large.');
    chunks.push(chunk);
  }
  let body;
  try { body = JSON.parse(Buffer.concat(chunks).toString('utf8')); }
  catch { throw new PortalError(400, 'The JSON request is invalid.'); }
  if (!body || typeof body !== 'object' || Array.isArray(body) || Object.keys(body).some(key => !allowed.includes(key))) {
    throw new PortalError(400, 'The request contains unsupported fields.');
  }
  return body;
}

const hashToken = value => createHash('sha256').update(value).digest('hex');
const sessionToken = req => /(?:^|;\s*)employee_session=([\w-]{43})(?:;|$)/.exec(req.headers.cookie ?? '')?.[1];
const sessionCookie = (token, age) => `employee_session=${token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${age}`;
const validDate = value => {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const ms = Date.parse(value);
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === value;
};

async function initialize(db, passwords) {
  db.exec(`PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS employees (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
      title TEXT NOT NULL, department TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('employee','admin')),
      salt BLOB NOT NULL, password_hash BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, employee_id TEXT NOT NULL REFERENCES employees(id), expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS leave_requests (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL REFERENCES employees(id),
      start_date TEXT NOT NULL, end_date TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','approved','declined')),
      created_at TEXT NOT NULL, decided_by TEXT REFERENCES employees(id), decided_at TEXT);`);
  const existing = db.prepare('SELECT 1 FROM employees WHERE id = ?');
  const insert = db.prepare('INSERT INTO employees VALUES (?, ?, ?, ?, ?, ?, ?, ?)');
  for (const employee of employees) {
    if (existing.get(employee.id)) continue;
    const password = passwords?.[employee.email];
    if (typeof password !== 'string' || password.length < 16 || Buffer.byteLength(password) > 128) {
      throw new Error('Supply a local demo password for each fictional employee.');
    }
    const salt = randomBytes(16);
    const hash = await derive(password, salt, 64);
    insert.run(employee.id, employee.email, employee.name, employee.title, employee.department, employee.role, salt, hash);
  }
}

function routes(db, now) {
  const profile = 'e.id, e.email, e.name, e.title, e.department, e.role';
  const byEmail = db.prepare('SELECT * FROM employees WHERE email = ?');
  const bySession = db.prepare(`SELECT ${profile} FROM sessions s JOIN employees e ON s.employee_id = e.id WHERE s.digest = ? AND s.expires > ?`);
  const issue = db.prepare('INSERT INTO sessions VALUES (?, ?, ?)');
  const revoke = db.prepare('DELETE FROM sessions WHERE digest = ?');
  const expire = db.prepare('DELETE FROM sessions WHERE expires <= ?');
  const directory = db.prepare('SELECT id, name, title, department FROM employees ORDER BY name');
  const mine = db.prepare('SELECT id, start_date, end_date, state FROM leave_requests WHERE employee_id = ? ORDER BY created_at DESC');
  const add = db.prepare("INSERT INTO leave_requests (id, employee_id, start_date, end_date, state, created_at) VALUES (?, ?, ?, ?, 'pending', ?)");
  const queue = db.prepare(`SELECT r.id, r.start_date, r.end_date, r.state, e.name AS employee_name FROM leave_requests r
    JOIN employees e ON r.employee_id = e.id ORDER BY r.created_at DESC`);
  const decide = db.prepare("UPDATE leave_requests SET state = ?, decided_by = ?, decided_at = ? WHERE id = ? AND state = 'pending'");
  const attempts = new Map();

  const handlers = new Map([
    ['GET /api/session', { run: ({ user }) => ({ user: user ?? null }) }],
    ['POST /api/login', { op: 'login', fields: ['email', 'password'], async run({ req, body, headers }) {
      const email = typeof body.email === 'string' ? body.email.trim().toLowerCase() : '';
      if (email.length > 96 || !/^[a-z0-9][a-z0-9._+-]*@example\.test$/.test(email)
          || typeof body.password !== 'string' || body.password.length < 10 || Buffer.byteLength(body.password) > 128) {
        throw new PortalError(400, 'Enter a fictional email and a valid demo password.');
      }
      const address = req.socket.remoteAddress;
      const current = now();
      let bucket = attempts.get(address);
      if (!bucket || bucket.until <= current) {
        bucket = { until: current + 60000, count: 0 };
        attempts.set(address, bucket);
      }
      if (bucket.count++ >= 24) throw new PortalError(429, 'Wait before trying again.', 'rate_limited');
      const employee = byEmail.get(email);
      const hash = await derive(body.password, employee?.salt ?? dummySalt, 64);
      const verified = timingSafeEqual(hash, employee?.password_hash ?? dummyHash);
      if (!employee || !verified) throw new PortalError(401, 'Email or password is incorrect.', 'denied');
      expire.run(current);
      const old = sessionToken(req);
      if (old) revoke.run(hashToken(old));
      const token = randomBytes(32).toString('base64url');
      issue.run(hashToken(token), employee.id, current + SESSION_AGE * 1000);
      headers['Set-Cookie'] = sessionCookie(token, SESSION_AGE);
      return { user: bySession.get(hashToken(token), current) };
    } }],
    ['POST /api/logout', { op: 'logout', fields: [], run({ req, headers }) {
      const token = sessionToken(req);
      if (token) revoke.run(hashToken(token));
      headers['Set-Cookie'] = sessionCookie('', 0);
      return { signedOut: true };
    } }],
    ['GET /api/profile', { op: 'profile_view', auth: true, run: ({ user }) => ({ user }) }],
    ['GET /api/directory', { op: 'directory_view', auth: true, run() {
      const people = directory.all();
      return { departments: [...new Set(people.map(employee => employee.department))].sort(), employees: people };
    } }],
    ['GET /api/leave', { op: 'leave_list', auth: true, run: ({ user }) => ({ requests: mine.all(user.id) }) }],
    ['POST /api/leave', { op: 'leave_request', auth: true, fields: ['startDate', 'endDate'], status: 201, run({ user, body }) {
      const { startDate, endDate } = body;
      const current = new Date(now()).toISOString();
      if (!validDate(startDate) || !validDate(endDate) || startDate < current.slice(0, 10)
          || startDate > endDate || Date.parse(endDate) - Date.parse(startDate) > 30 * 86400000) {
        throw new PortalError(400, 'Choose an upcoming date range of 31 days or fewer.');
      }
      const id = randomUUID();
      add.run(id, user.id, startDate, endDate, current);
      return { id, state: 'pending' };
    } }],
    ['GET /api/admin/leave', { op: 'leave_review', auth: true, admin: true, run: () => ({ requests: queue.all() }) }],
  ]);
  const decision = { op: 'leave_decide', auth: true, admin: true, fields: ['decision'], run({ user, body, id }) {
    if (!['approved', 'declined'].includes(body.decision)) throw new PortalError(400, 'Choose approve or decline.');
    if (!decide.run(body.decision, user.id, new Date(now()).toISOString(), id).changes) {
      throw new PortalError(409, 'This request is no longer pending.', 'conflict');
    }
    return { id, state: body.decision };
  } };

  return { handlers, decision, user(req) {
    const token = sessionToken(req);
    return token ? bySession.get(hashToken(token), now()) : null;
  } };
}

export async function createPortal({ database = ':memory:', passwords, collector = 'http://127.0.0.1:18002',
  now = Date.now, send, log = console.log, telemetryInterval = 1000 } = {}) {
  const endpoint = collectorEndpoint(collector);
  const db = new DatabaseSync(database);
  try { await initialize(db, passwords); } catch (error) { db.close(); throw error; }
  const telemetry = createApplicationTelemetry(db, { identity, operations, collector: endpoint, send, log });
  const portal = routes(db, now);
  const server = createServer(async (req, res) => {
    const headers = headersFor();
    let handler;
    let status = 200;
    let outcome = 'success';
    let payload;
    try {
      const localHosts = [`127.0.0.1:${req.socket.localPort}`, `localhost:${req.socket.localPort}`];
      if (!localHosts.includes(req.headers.host)) throw new PortalError(403, 'Use the local portal address.', 'denied');
      const path = new URL(req.url, 'http://localhost').pathname;
      if (req.method === 'GET' && files.has(path)) {
        const [file, contentType] = files.get(path);
        const data = await readFile(new URL(`public/${file}`, import.meta.url));
        res.writeHead(200, { ...headers, 'Content-Type': contentType });
        res.end(data);
        return;
      }
      if (req.method === 'GET' && path === '/health') {
        payload = { status: 'ok', application_id: identity.application_id, asset_id: identity.asset_id, pendingTelemetry: telemetry.pending() };
      } else {
        const match = /^\/api\/admin\/leave\/([a-f\d-]{36})\/decision$/.exec(path);
        handler = match && req.method === 'POST' ? portal.decision : portal.handlers.get(`${req.method} ${path}`);
        if (!handler) throw new PortalError(404, 'This route does not exist.');
        if (handler.fields && req.headers.origin && req.headers.origin !== `http://${req.headers.host}`) {
          throw new PortalError(403, 'The request must come from the portal.', 'denied');
        }
        const user = portal.user(req);
        if (handler.auth && !user) throw new PortalError(401, 'Sign in to continue.', 'denied');
        if (handler.admin && user.role !== 'admin') throw new PortalError(403, 'Administrator access is required.', 'denied');
        const body = handler.fields ? await readBody(req, handler.fields) : undefined;
        payload = await handler.run({ req, user, body, headers, id: match?.[1] });
        status = handler.status ?? 200;
      }
    } catch (error) {
      const known = error instanceof PortalError;
      status = known ? error.status : 500;
      outcome = known ? error.outcome : 'error';
      payload = { error: known ? error.message : 'The portal could not complete the request.' };
      if (status === 413) headers.Connection = 'close';
      if (status === 429) headers['Retry-After'] = '60';
    }
    if (handler?.op) {
      try { telemetry.record(handler.op, outcome); }
      catch { log(JSON.stringify({ type: 'telemetry_queue_error', operation: handler.op })); }
    }
    res.writeHead(status, headers);
    res.end(JSON.stringify(payload));
  });
  const timer = telemetryInterval > 0 ? setInterval(() => void telemetry.flush(), telemetryInterval) : undefined;
  return { server, telemetry, async close() {
    clearInterval(timer);
    if (server.listening) await new Promise((done, reject) => server.close(error => error ? reject(error) : done()));
    await telemetry.flush();
    db.close();
  } };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.EMPLOYEE_PORT ?? identity.port);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('Invalid EMPLOYEE_PORT');
  const directory = resolve(process.env.EMPLOYEE_DATA_DIR ?? fileURLToPath(new URL('.data', import.meta.url)));
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const database = join(directory, 'portal.sqlite');
  const passwords = await loadDemoPasswords(join(directory, 'demo-accounts.json'), database);
  const portal = await createPortal({ database, passwords, collector: process.env.AEGIS_COLLECTOR_URL });
  portal.server.listen(port, '127.0.0.1', () => console.log(`Employee Management Portal listening at http://127.0.0.1:${port}`));
  for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => void portal.close());
}
