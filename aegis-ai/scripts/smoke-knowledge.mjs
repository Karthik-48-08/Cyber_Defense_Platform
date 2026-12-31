import assert from 'node:assert/strict';

const detector = 'http://127.0.0.1:18004/api/v1';
const agent = 'http://127.0.0.1:18005/api/v1';
const expected = { authentication_anomaly: 'auth-review-v1', denied_access: 'access-review-v1',
  abnormal_traffic: 'traffic-review-v1', suspicious_data_access: 'data-review-v1' };

async function read(url) {
  const result = await fetch(url, { signal: AbortSignal.timeout(20_000) });
  assert.equal(result.status, 200, url);
  return result.json();
}
const runs = await read(detector + '/simulations/runs?limit=100');
const investigations = await read(agent + '/investigations?limit=100');
const matched = new Set();
let history = 0;
for (const run of runs) {
  const reference = expected[run.scenario];
  const key = run.application_id + '/' + run.scenario;
  if (!reference || matched.has(key) || run.status !== 'completed' || !run.incident_count) continue;
  const detail = await read(detector + '/simulations/runs/' + run.id);
  const incident = detail.incidents[0];
  if (!investigations.some(item => item.incident_id === incident.id && item.status === 'completed')) continue;
  const report = await read(agent + '/investigations/' + incident.id + '/report');
  const citation = report.knowledge.find(item => item.id === reference);
  assert.ok(citation, key);
  assert.deepEqual(report.application_ids, [run.application_id]);
  const document = await read('http://127.0.0.1:18005' + citation.source);
  assert.equal(citation.excerpt, document.excerpt);
  for (const historical of report.knowledge.filter(item => item.kind === 'laboratory_incident')) {
    const prior = await read('http://127.0.0.1:18005' + historical.source);
    assert.deepEqual(prior.application_ids, report.application_ids);
    history++;
  }
  matched.add(key);
}
assert.equal(matched.size, 8);
console.log(`Verified curated citation relevance and canonical source text in ${matched.size} application/category pairs; ${history} scoped historical references.`);
