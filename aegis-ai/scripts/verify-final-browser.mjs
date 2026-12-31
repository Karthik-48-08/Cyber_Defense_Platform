import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const soc = 'http://127.0.0.1:13000';
const chrome = process.env.CHROME_PATH || join(process.env.ProgramFiles, 'Google/Chrome/Application/chrome.exe');
const benchmark = JSON.parse(await readFile(new URL(process.argv.includes('--live') ?
  '../docs/final/performance-live.json' : '../docs/final/performance-fallback.json', import.meta.url)));
const { incident_id, run_id, application } = benchmark.samples[0];
const context = new URLSearchParams({ asset_id: application + '-local', simulation_run_id: run_id });
const views = [
  ['/', ['SOC Dashboard', 'Backend service health', 'Field Supply']],
  ['/applications?' + context, ['Field Supply', 'Security logs']],
  ['/simulator?run_id=' + run_id, ['Simulation Engine', 'Authentication anomaly']],
  ['/logs?' + context, ['Security Logs', 'Synthetic', 'rate_limited']],
  ['/alerts?' + context, ['Alerts', 'Sigma']],
  ['/incidents?' + context, ['Incidents', 'Multi-Alert Incident']],
  ['/agent-activity', ['Agent Activity', incident_id]],
  ['/tasks?incident_id=' + incident_id, ['Response Center', incident_id]],
  ['/knowledge', ['Threat Intelligence and Knowledge', 'Review authentication anomalies']],
  ['/ml', ['ML Evaluation', 'Independent shadow policy evaluation']],
  ['/reports?incident_id=' + incident_id, ['Reports and Exports', 'Chronological security timeline', 'Export JSON',
    'simulated success', benchmark.mode === 'model_prioritized' ? 'Live model' : 'Deterministic explanation']],
  ['/rules', ['Detection Rules', 'Field Supply Sign-in Rate Limit Reached']],
  ['http://127.0.0.1:13010', ['Field Supply']],
  ['http://127.0.0.1:13020', ['Employee']],
];

async function until(probe, label) {
  const deadline = performance.now() + 80000;
  while (performance.now() < deadline) {
    try { if (await probe()) return; } catch { /* retry after startup/navigation */ }
    await sleep(400);
  }
  throw new Error('Browser check timed out: ' + label);
}

const profile = await mkdtemp(join(tmpdir(), 'aegis-browser-'));
const child = spawn(chrome, ['--headless=new', '--no-first-run', '--disable-background-networking',
  '--remote-debugging-port=0', '--renderer-process-limit=1', '--user-data-dir=' + profile, 'about:blank'],
{ stdio: 'ignore', windowsHide: true });
let launchError;
child.on('error', error => { launchError = error; });
let socket;
try {
  let port;
  await until(async () => {
    port = (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0];
    return Boolean(port);
  }, 'Chrome DevTools port');
  if (launchError) throw launchError;
  const targets = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  socket = new WebSocket(targets.find(item => item.type === 'page').webSocketDebuggerUrl);
  await until(() => socket.readyState === WebSocket.OPEN, 'Chrome DevTools connection');
  let id = 0;
  const command = (method, params) => new Promise((resolve, reject) => {
    const commandId = ++id;
    const listener = event => {
      const response = JSON.parse(event.data);
      if (response.id !== commandId) return;
      socket.removeEventListener('message', listener);
      clearTimeout(timer);
      if (response.error) reject(new Error(response.error.message));
      else resolve(response.result);
    };
    const timer = setTimeout(() => {
      socket.removeEventListener('message', listener);
      reject(new Error(method + ' timed out'));
    }, 60000);
    socket.addEventListener('message', listener);
    socket.send(JSON.stringify({ id: commandId, method, params }));
  });
  for (const [route, markers] of views) {
    const url = route.startsWith('http') ? route : soc + route;
    const response = await fetch(url, { signal: AbortSignal.timeout(90000) });
    if (!response.ok) throw new Error(route + ' returned HTTP ' + response.status);
    await response.text();
    await command('Runtime.evaluate', { expression: `setTimeout(() => location.assign(${JSON.stringify(url)}), 0)` });
    let missing = markers;
    await until(async () => {
      const probe = await command('Runtime.evaluate', { expression: 'JSON.stringify({url:location.href,text:document.body?.innerText ?? ""})', returnByValue: true });
      const { url: current, text } = JSON.parse(probe.result.value);
      missing = markers.filter(marker => !text.toLowerCase().includes(marker.toLowerCase()));
      return current.replace(/\/$/, '') === url.replace(/\/$/, '') && !missing.length;
    }, route).catch(() => { throw new Error(route + ' missing browser markers: ' + missing.join(', ')); });
    console.log('Chrome verified ' + route.split('?')[0]);
  }
} finally {
  socket?.close();
  if (child.exitCode === null) {
    child.kill();
    for (let attempt = 0; attempt < 30 && child.exitCode === null && child.signalCode === null; attempt++) await sleep(200);
  }
  await rm(profile, { recursive: true, force: true, maxRetries: 4 }).catch(() => {});
}
