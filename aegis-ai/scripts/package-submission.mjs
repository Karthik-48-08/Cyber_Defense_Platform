import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

process.chdir(fileURLToPath(new URL('../', import.meta.url)));
const work = '.lab-runtime';
await mkdir(work, { recursive: true });

const trees = [
  'frontend/app', 'frontend/src/components', 'frontend/src/lib', 'frontend/public',
  'monitored-store', 'employee-portal', 'shared', 'scripts', 'infrastructure/docker',
  'services/gateway', 'services/telemetry-collector', 'services/detection-engine', 'services/agent-orchestrator',
  'docs/final',
];
const files = ['.gitignore', 'README.md', 'frontend/package.json', 'frontend/package-lock.json',
  'frontend/next.config.js', 'frontend/tailwind.config.js', 'frontend/postcss.config.js', 'frontend/tsconfig.json'];
const sourceExtensions = /\.(py|[cm]?js|jsx|ts|tsx|css|html|json|md|yml|yaml|toml|txt|sql|ini|ps1|sh|png|svg|zip)$/i;
const blocked = /^(\.|node_modules$|__pycache__$|venv$|ml-artifacts$|coverage$|dist$)|(?:token|password|secret|credential|demo-accounts|\.env)(?:[.-]|$)/i;

async function walk(path) {
  let entries;
  try { entries = await readdir(path, { withFileTypes: true }); }
  catch (error) { if (error.code === 'ENOENT') return; throw error; }
  for (const entry of entries) {
    if (blocked.test(entry.name)) continue;
    const member = path + '/' + entry.name;
    if (entry.isDirectory()) await walk(member);
    else if (entry.isFile() && (entry.name === 'Dockerfile' || sourceExtensions.test(entry.name))) files.push(member);
  }
}
for (const tree of trees) await walk(tree);

const modelDir = 'services/detection-engine/ml-artifacts';
for (const entry of await readdir(modelDir, { withFileTypes: true })) {
  if (entry.isFile() && /^(?:application|public-network)-(?:evaluation\.json|refinement\.json|v1-42-[a-f0-9]{12}-[a-z_]+\.joblib)$/.test(entry.name)) {
    files.push(modelDir + '/' + entry.name);
  }
}
const all = [...new Set(files)].sort();
const approved = [];
for (const path of all) {
  assert.ok(!path.includes('..') && !path.includes('\\') && !path.includes('\n'), 'Unexpected submission path');
  try { if ((await stat(path)).isFile()) approved.push(path); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
}
assert.ok(approved.includes(modelDir + '/application-evaluation.json'), 'Application report is required');
assert.ok(approved.includes('docs/final/technical-report.md'), 'Final documentation is required');

const secrets = [];
for (const path of ['.lab-auth/lab.env', 'employee-portal/.data/demo-accounts.json']) {
  try {
    const content = await readFile(path, 'utf8');
    const candidates = path.endsWith('.json') ? Object.values(JSON.parse(content)) :
      content.split(/\r?\n/).filter(line => /_(?:PASSWORD|ROTATED|SECRET)=/.test(line)).map(line => line.split('=', 2)[1]);
    secrets.push(...candidates.filter(value => typeof value === 'string' && value.length >= 12));
  } catch (error) { if (error.code !== 'ENOENT') throw error; }
}
for (const path of approved) {
  const data = await readFile(path);
  assert.ok(!secrets.some(value => data.includes(Buffer.from(value))), 'Local credentials detected in a submission file');
}
const manifest = join(work, 'submission-files.txt');
const archive = join(work, 'aegis-submission.zip');
await writeFile(manifest, approved.join('\n') + '\n');
const built = spawnSync('tar.exe', ['-a', '-cf', archive, '-T', manifest], { stdio: 'inherit', windowsHide: true });
assert.equal(built.status, 0, 'Could not write ZIP');
const verified = spawnSync('tar.exe', ['-tf', archive], { encoding: 'utf8', windowsHide: true });
assert.equal(verified.status, 0, 'Could not verify ZIP');
assert.deepEqual(verified.stdout.trim().split(/\r?\n/).sort(), approved);
console.log('Verified ' + approved.length + ' allowlisted files in .lab-runtime/aegis-submission.zip');
