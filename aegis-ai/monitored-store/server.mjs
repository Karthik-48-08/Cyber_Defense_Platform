import { createHash, randomBytes, randomUUID, scrypt, timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';
import { mkdir, readFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { products } from './catalog.mjs';
import { collectorEndpoint, createTelemetry, identity } from './telemetry.mjs';

const derive = promisify(scrypt);
const dummySalt = randomBytes(16);
const dummyHash = randomBytes(64);
const sessionAge = 12 * 60 * 60;
const productById = new Map(products.map(product => [product.id, product]));
const assets = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/store.css', ['store.css', 'text/css; charset=utf-8']],
  ['/store.js', ['store.js', 'text/javascript; charset=utf-8']],
  ['/catalog.png', ['catalog.png', 'image/png']],
]);
const securityHeaders = {
  'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
  'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store',
};

class RequestError extends Error {
  constructor(status, message, outcome = 'invalid') {
    super(message);
    this.status = status;
    this.outcome = outcome;
  }
}

async function jsonBody(req, allowed) {
  if (req.headers['content-type']?.split(';')[0].trim() !== 'application/json') {
    throw new RequestError(415, 'Send a JSON request.');
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > 8192) throw new RequestError(413, 'Request is too large.');
    chunks.push(chunk);
  }
  let data;
  try { data = JSON.parse(Buffer.concat(chunks).toString('utf8')); }
  catch { throw new RequestError(400, 'The JSON request is invalid.'); }
  if (!data || typeof data !== 'object' || Array.isArray(data) || Object.keys(data).some(key => !allowed.includes(key))) {
    throw new RequestError(400, 'The request contains unsupported fields.');
  }
  return data;
}

function credentials(body) {
  const email = typeof body.email === 'string' ? body.email.trim().toLowerCase() : '';
  if (email.length > 96 || !/^[a-z0-9][a-z0-9._+-]*@example\.test$/.test(email)) {
    throw new RequestError(400, 'Use a fictional @example.test email address.');
  }
  if (typeof body.password !== 'string' || body.password.length < 10 || Buffer.byteLength(body.password) > 128) {
    throw new RequestError(400, 'Enter a demo password of at least 10 characters and at most 128 bytes.');
  }
  return { email, password: body.password };
}

const tokenDigest = token => createHash('sha256').update(token).digest('hex');
const sessionCookie = (token, age) => `field_session=${token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${age}`;
const cookieToken = req => /(?:^|;\s*)field_session=([\w-]{43})(?:;|$)/.exec(req.headers.cookie ?? '')?.[1];

function prepareStore(path) {
  const db = new DatabaseSync(path);
  db.exec(`PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, hash BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS cart (user_id TEXT NOT NULL REFERENCES users(id), product_id TEXT NOT NULL,
      quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 20), PRIMARY KEY(user_id, product_id));
    CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
      created_at TEXT NOT NULL, lines TEXT NOT NULL, total_cents INTEGER NOT NULL);`);
  return db;
}

function makeHandlers(db, now) {
  const newUser = db.prepare('INSERT INTO users VALUES (?, ?, ?, ?) ON CONFLICT(email) DO NOTHING');
  const findUser = db.prepare('SELECT * FROM users WHERE email = ?');
  const sessionUser = db.prepare('SELECT users.id, users.email FROM sessions JOIN users ON users.id = sessions.user_id WHERE digest = ? AND expires > ?');
  const newSession = db.prepare('INSERT INTO sessions VALUES (?, ?, ?)');
  const clearSession = db.prepare('DELETE FROM sessions WHERE digest = ?');
  const clearExpired = db.prepare('DELETE FROM sessions WHERE expires <= ?');
  const readCart = db.prepare('SELECT product_id, quantity FROM cart WHERE user_id = ? ORDER BY product_id');
  const removeLine = db.prepare('DELETE FROM cart WHERE user_id = ? AND product_id = ?');
  const saveLine = db.prepare('INSERT INTO cart VALUES (?, ?, ?) ON CONFLICT(user_id, product_id) DO UPDATE SET quantity = excluded.quantity');
  const newOrder = db.prepare('INSERT INTO orders VALUES (?, ?, ?, ?, ?)');
  const clearCart = db.prepare('DELETE FROM cart WHERE user_id = ?');
  const buckets = new Map();

  function limit(key, maximum) {
    const time = now();
    if (buckets.size >= 512) {
      for (const [id, bucket] of buckets) if (bucket.until <= time) buckets.delete(id);
    }
    let bucket = buckets.get(key);
    if (!bucket || bucket.until <= time) {
      if (buckets.size >= 512 && !bucket) throw new RequestError(429, 'Please wait before retrying.', 'rate_limited');
      bucket = { attempts: 0, until: time + 60000 };
      buckets.set(key, bucket);
    }
    if (bucket.attempts >= maximum) throw new RequestError(429, 'Please wait before retrying.', 'rate_limited');
    bucket.attempts++;
  }

  function cart(user) {
    const lines = readCart.all(user.id).flatMap(({ product_id, quantity }) => {
      const product = productById.get(product_id);
      return product ? [{ ...product, quantity, subtotalCents: product.cents * quantity }] : [];
    });
    return { lines, totalCents: lines.reduce((sum, line) => sum + line.subtotalCents, 0) };
  }

  function transaction(callback) {
    db.exec('BEGIN IMMEDIATE');
    try {
      const result = callback();
      db.exec('COMMIT');
      return result;
    } catch (error) {
      db.exec('ROLLBACK');
      throw error;
    }
  }

  const handlers = new Map([
    ['GET /api/products', { operation: 'catalog_view', run: () => ({ products }) }],
    ['GET /api/session', { run: ({ user }) => ({ user: user ? { email: user.email } : null }) }],
    ['POST /api/register', { operation: 'register', body: ['email', 'password'], async run({ req, body }) {
      limit(`register:${req.socket.remoteAddress}`, 15);
      const { email, password } = credentials(body);
      const salt = randomBytes(16);
      const hash = await derive(password, salt, 64);
      if (!newUser.run(randomUUID(), email, salt, hash).changes) {
        throw new RequestError(409, 'This demo account already exists.', 'conflict');
      }
      return { registered: true };
    } }],
    ['POST /api/login', { operation: 'login', body: ['email', 'password'], async run({ req, body, headers }) {
      limit(`login:${req.socket.remoteAddress}`, 30);
      const { email, password } = credentials(body);
      const accountKey = `account:${email}`;
      limit(accountKey, 5);
      const user = findUser.get(email);
      const hash = await derive(password, user?.salt ?? dummySalt, 64);
      const matched = timingSafeEqual(hash, user?.hash ?? dummyHash);
      if (!matched || !user) throw new RequestError(401, 'Email or password is incorrect.', 'denied');
      const token = randomBytes(32).toString('base64url');
      transaction(() => {
        clearExpired.run(now());
        const old = cookieToken(req);
        if (old) clearSession.run(tokenDigest(old));
        newSession.run(tokenDigest(token), user.id, now() + sessionAge * 1000);
      });
      buckets.delete(accountKey);
      headers['Set-Cookie'] = sessionCookie(token, sessionAge);
      return { email: user.email };
    } }],
    ['POST /api/logout', { operation: 'logout', body: [], run({ req, headers }) {
      const token = cookieToken(req);
      if (token) clearSession.run(tokenDigest(token));
      headers['Set-Cookie'] = sessionCookie('', 0);
      return { signedOut: true };
    } }],
    ['GET /api/cart', { auth: true, run: ({ user }) => cart(user) }],
    ['PUT /api/cart', { operation: 'cart_update', auth: true, body: ['productId', 'quantity'], run({ user, body }) {
      const { productId, quantity } = body;
      if (!productById.has(productId) || !Number.isInteger(quantity) || quantity < 0 || quantity > 20) {
        throw new RequestError(400, 'Choose a catalog product and a whole quantity from 0 to 20.');
      }
      if (quantity === 0) removeLine.run(user.id, productId);
      else saveLine.run(user.id, productId, quantity);
      return cart(user);
    } }],
    ['POST /api/orders', { operation: 'order_place', auth: true, body: [], run({ user }) {
      return transaction(() => {
        const current = cart(user);
        if (!current.lines.length) throw new RequestError(409, 'Add an item before placing an order.', 'conflict');
        const id = randomUUID();
        const createdAt = new Date(now()).toISOString();
        newOrder.run(id, user.id, createdAt, JSON.stringify(current.lines), current.totalCents);
        clearCart.run(user.id);
        return { id, createdAt, totalCents: current.totalCents };
      });
    } }],
  ]);

  return { handlers, getUser(req) {
    const token = cookieToken(req);
    return token ? sessionUser.get(tokenDigest(token), now()) : undefined;
  } };
}

export function createStore({ database = ':memory:', collector = 'http://127.0.0.1:18002',
  now = Date.now, send, log = console.log, telemetryInterval = 1000 } = {}) {
  const endpoint = collectorEndpoint(collector);
  const db = prepareStore(database);
  const telemetry = createTelemetry(db, { collector: endpoint, send, log });
  const { handlers, getUser } = makeHandlers(db, now);
  const server = createServer(async (req, res) => {
    const headers = { ...securityHeaders, 'Content-Type': 'application/json; charset=utf-8' };
    let handler;
    let outcome = 'success';
    let status = 200;
    let response;
    try {
      const localHosts = [`127.0.0.1:${req.socket.localPort}`, `localhost:${req.socket.localPort}`, `[::1]:${req.socket.localPort}`];
      if (!localHosts.includes(req.headers.host)) throw new RequestError(403, 'Use the local storefront address.', 'denied');
      const path = new URL(req.url, 'http://localhost').pathname;
      if (req.method === 'GET' && assets.has(path)) {
        const [file, contentType] = assets.get(path);
        const data = await readFile(new URL(`public/${file}`, import.meta.url));
        res.writeHead(200, { ...headers, 'Content-Type': contentType });
        res.end(data);
        return;
      }
      if (req.method === 'GET' && path === '/health') {
        response = { status: 'ok', application_id: identity.application_id, asset_id: identity.asset_id, pendingTelemetry: telemetry.pending() };
      } else {
        handler = handlers.get(`${req.method} ${path}`);
        if (!handler) throw new RequestError(404, 'This route does not exist.');
        if (handler.body && req.headers.origin && req.headers.origin !== `http://${req.headers.host}`) {
          throw new RequestError(403, 'The request must come from the storefront.', 'denied');
        }
        const user = getUser(req);
        if (handler.auth && !user) throw new RequestError(401, 'Sign in to continue.', 'denied');
        const body = handler.body ? await jsonBody(req, handler.body) : undefined;
        response = await handler.run({ req, user, body, headers });
        if (['register', 'order_place'].includes(handler.operation)) status = 201;
      }
    } catch (error) {
      const known = error instanceof RequestError;
      status = known ? error.status : 500;
      outcome = known ? error.outcome : 'error';
      response = { error: known ? error.message : 'The storefront could not complete the request.' };
      if (status === 413) headers.Connection = 'close';
      if (status === 429) headers['Retry-After'] = '60';
    }
    if (handler?.operation) {
      try { telemetry.record(handler.operation, outcome); }
      catch { log(JSON.stringify({ type: 'telemetry_queue_error', operation: handler.operation })); }
    }
    res.writeHead(status, headers);
    res.end(JSON.stringify(response));
  });
  let timer;
  if (telemetryInterval > 0) timer = setInterval(() => void telemetry.flush(), telemetryInterval);
  return { server, telemetry, async close() {
    clearInterval(timer);
    if (server.listening) await new Promise((done, reject) => server.close(error => error ? reject(error) : done()));
    await telemetry.flush();
    db.close();
  } };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.STORE_PORT ?? 13010);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('Invalid STORE_PORT');
  const database = resolve(process.env.STORE_DATABASE ?? fileURLToPath(new URL('.data/store.sqlite', import.meta.url)));
  await mkdir(dirname(database), { recursive: true });
  const store = createStore({ database, collector: process.env.AEGIS_COLLECTOR_URL });
  store.server.listen(port, '127.0.0.1', () => console.log(`Field Supply listening at http://127.0.0.1:${port}`));
  for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => void store.close());
}
