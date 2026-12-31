import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { employees } from '../employee-portal/accounts.mjs';

const soc = 'http://127.0.0.1:13000';
const detection = `${soc}/api/detection/api/v1`;
const collector = 'http://127.0.0.1:18002/api/v1/telemetry/events';
const portal = 'http://127.0.0.1:13020';
const store = 'http://127.0.0.1:13010';
const storeId = 'aegis-demo-store';
const portalId = 'aegis-employee-portal';

async function request(url, { body, headers = {}, status = 200 } = {}) {
  const response = await fetch(url, {
    signal: AbortSignal.timeout(45_000),
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? headers : { 'Content-Type': 'application/json', ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  assert.equal(response.status, status, url);
  return response;
}

const read = async url => (await request(url)).json();
const observations = app => read(`${detection}/ml/observations?limit=200&application_id=${app}`);

async function eventually(load, ready, description) {
  for (let attempt = 0; attempt < 80; attempt++) {
    const value = await load();
    if (ready(value)) return value;
    await delay(750);
  }
  throw new Error(`Timed out waiting for ${description}`);
}

const evaluation = await read(`${detection}/ml/evaluation`);
const applicationReport = evaluation.reports.application;
const publicReport = evaluation.reports['public-network'];
assert.equal(evaluation.active_model_version, applicationReport.model_version);
assert.ok(publicReport.results.logistic_regression.confusion_matrix.length === 2);
assert.ok(applicationReport.results.sigma.confusion_matrix.length === 2);
const started = Date.now();
const accountsPath = process.env.EMPLOYEE_DATA_DIR ? join(process.env.EMPLOYEE_DATA_DIR, 'demo-accounts.json') :
  new URL('../employee-portal/.data/demo-accounts.json', import.meta.url);
const credentials = JSON.parse(await readFile(accountsPath, 'utf8'));
const employee = employees.find(account => account.role === 'employee');
assert.ok((await read(`${store}/api/products`)).products.length > 0);
const login = await request(`${portal}/api/login`, { body: { email: employee.email, password: credentials[employee.email] } });
const session = login.headers.get('set-cookie')?.split(';')[0];
assert.ok(session);
await request(`${portal}/api/profile`, { headers: { Cookie: session } });
await request(`${portal}/api/logout`, { body: {}, headers: { Cookie: session } });
for (const [app, operation] of [[storeId, 'catalog_view'], [portalId, 'profile_view']]) {
  const seen = await eventually(() => observations(app), rows => rows.some(row =>
    Date.parse(row.source_timestamp) >= started && row.feature_evidence.operation === operation), `${app} normal activity`);
  const live = seen.find(row => Date.parse(row.source_timestamp) >= started && row.feature_evidence.operation === operation);
  assert.ok(!live.simulation_run_id);
  assert.equal(live.application_id, app);
  assert.equal(live.model_version, evaluation.active_model_version);
  assert.ok(!JSON.stringify(live).includes(credentials[employee.email]));
  assert.ok(!JSON.stringify(live).includes(session));
  assert.ok(!JSON.stringify(live).includes(employee.email));
}

async function fixture(category, operation, outcome, count) {
  const timestamp = new Date().toISOString();
  const occurrence_id = randomUUID();
  const payload = { application_id: storeId, environment: 'local-lab', occurrence_id, timestamp,
    category, operation, outcome, features: { request_count: count } };
  const body = { source_type: 'application', asset_id: `${storeId}-local`, payload };
  const receipt = await (await request(collector, { body, status: 202 })).json();
  assert.equal(receipt.accepted, 1);
  const id = receipt.event_ids[0];
  const rows = await eventually(() => observations(storeId), items => items.some(item => item.event_id === id), `${category} shadow evidence`);
  const result = rows.find(item => item.event_id === id);
  assert.equal(result.occurrence_id, occurrence_id);
  assert.equal(Date.parse(result.source_timestamp), Date.parse(timestamp));
  assert.equal(result.asset_id, body.asset_id);
  assert.equal(result.feature_evidence.request_count, count);
  const indexed = await eventually(() => read(`${soc}/api/monitored-events?event_type=application&asset_id=${body.asset_id}&category=${category}`),
    value => value.events.some(event => event.event_id === id), `${category} indexed event`);
  assert.equal(indexed.events.find(event => event.event_id === id).occurrence_id, occurrence_id);
  return result;
}

const mlOnly = await fixture('traffic', 'request_summary', 'success', 195);
assert.equal(mlOnly.signal, 'ml');
assert.equal(mlOnly.prediction, 'abnormal_traffic');
assert.deepEqual(mlOnly.sigma_alert_ids, []);
const alertScope = `${detection}/alerts?asset_id=${mlOnly.asset_id}&category=traffic&limit=100&hours=1`;
assert.ok(!(await read(alertScope)).some(alert => alert.source_event_id === mlOnly.event_id));
const sigmaOnly = await fixture('authorization', 'restricted_resource_access', 'denied', 1);
assert.equal(sigmaOnly.signal, 'sigma');
assert.equal(sigmaOnly.prediction, 'normal');
const sigmaAlert = await read(`${detection}/alerts/${sigmaOnly.sigma_alert_ids[0]}`);
assert.equal(sigmaAlert.source_event_id, sigmaOnly.event_id);

const run = await (await request(`${detection}/simulations/runs`, {
  body: { application_id: portalId, scenario: 'abnormal_traffic', seed: 58 }, status: 202,
})).json();
const detailed = await eventually(() => read(`${detection}/simulations/runs/${run.id}`), item => item.status === 'completed', 'completed simulation');
const collected = await eventually(() => observations(portalId),
  items => items.filter(item => item.simulation_run_id === run.id).length === detailed.generated_count, 'simulation observations');
const combined = collected.filter(item => item.simulation_run_id === run.id && item.signal === 'combined');
assert.equal(combined.length, detailed.alert_count);
assert.equal(combined.length, 2);
assert.equal(detailed.incidents.length, 1);
for (const item of combined) {
  const original = detailed.events.find(event => event.event_id === item.event_id);
  assert.equal(item.occurrence_id, original.occurrence_id);
  assert.ok(item.sigma_alert_ids.length > 0);
}
console.log('Verified both applications, ML-only evidence without an alert, Sigma-only evidence, and combined simulation evidence.');

async function verifyBrowser() {
  const chrome = process.env.CHROME_PATH ??
    join(process.env.ProgramFiles ?? 'C:/Program Files', 'Google/Chrome/Application/chrome.exe');
  const temporaryRoot = resolve(tmpdir());
  const profile = await mkdtemp(join(temporaryRoot, 'aegis-ml-browser-'));
  const browser = spawn(chrome, ['--headless=new', '--no-first-run', '--disable-background-networking',
    '--no-proxy-server', '--renderer-process-limit=1', '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'],
    { windowsHide: true, stdio: 'ignore' });
  let browserError;
  browser.on('error', error => { browserError = error; });
  let socket;
  try {
    const port = await eventually(async () => {
      if (browserError) throw browserError;
      try {
        return (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0];
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
        return null;
      }
    }, Boolean, 'Chrome DevTools');
    const tabs = await read(`http://127.0.0.1:${port}/json/list`);
    socket = new WebSocket(tabs.find(tab => tab.type === 'page').webSocketDebuggerUrl);
    await new Promise((ready, failed) => {
      const timer = setTimeout(() => failed(new Error('Chrome DevTools socket timed out')), 5000);
      socket.addEventListener('open', () => { clearTimeout(timer); ready(); }, { once: true });
      socket.addEventListener('error', () => { clearTimeout(timer); failed(new Error('Chrome DevTools unavailable')); }, { once: true });
    });
    let id = 0;
    async function command(method, params = {}) {
      const requestId = ++id;
      return new Promise((accept, reject) => {
        const listener = ({ data }) => {
          const response = JSON.parse(data);
          if (response.id !== requestId) return;
          clearTimeout(timer);
          socket.removeEventListener('message', listener);
          if (response.error) reject(new Error(response.error.message));
          else accept(response.result);
        };
        const timer = setTimeout(() => {
          socket.removeEventListener('message', listener);
          reject(new Error(`Chrome DevTools timed out for ${method}`));
        }, 10_000);
        socket.addEventListener('message', listener);
        socket.send(JSON.stringify({ id: requestId, method, params }));
      });
    }
    const evaluate = async expression => {
      const value = await command('Runtime.evaluate', { expression, returnByValue: true });
      if (value.exceptionDetails) throw new Error(value.exceptionDetails.text);
      return value.result.value;
    };
    const pageText = () => evaluate('document.body?.innerText ?? ""');
    const choose = (selector, value) => evaluate(`(() => {
      const select = document.querySelector(${JSON.stringify(selector)});
      select.value = ${JSON.stringify(value)};
      select.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await command('Page.navigate', { url: `${soc}/ml` });
    const expected = `${(applicationReport.results.logistic_regression.f1 * 100).toFixed(1)}%`;
    await eventually(pageText, value => value.includes('Synthetic application telemetry') && value.includes(expected) &&
      value.includes('Binary confusion matrix') && value.includes('ML only') && value.includes('Combined') && value.includes('Sigma only'),
      'SOC metrics and evidence source labels rendered in Chrome');
    await choose('#ml-dataset', 'public-network');
    await eventually(pageText, value => value.includes('CSE-CIC-IDS2018 network flows') &&
      value.includes(publicReport.model_version) && value.includes('Held-out model comparison'), 'public report in Chrome');
    await choose('#ml-application', portalId);
    await eventually(() => evaluate(`Array.from(document.querySelector('#shadow-heading').closest('section').querySelectorAll('tbody tr'),
      row => [row.cells[0].innerText, row.cells[1].innerText])`),
      rows => rows.length > 0 && rows.every(row => row[0].includes('Employee Management Portal')) &&
        rows.some(row => row[1] === 'Combined'), 'portal evidence filter in Chrome');
    console.log('Chrome verified measured metrics, a confusion matrix, both evaluations, all evidence origins, and the application filter.');
  } finally {
    socket?.close();
    if (browser.pid && browser.exitCode === null) {
      browser.kill();
      for (let attempt = 0; attempt < 20 && browser.exitCode === null && browser.signalCode === null; attempt++) {
        await delay(100);
      }
    }
    if (dirname(profile) === temporaryRoot) {
      await rm(profile, { recursive: true, force: true, maxRetries: 3 }).catch(() => {});
    }
  }
}

if (process.argv.includes('--browser')) await verifyBrowser();
