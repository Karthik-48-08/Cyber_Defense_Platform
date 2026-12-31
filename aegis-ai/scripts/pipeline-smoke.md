# Isolated pipeline smoke test

From `aegis-ai`, start only the pipeline and its dependencies. The Compose project uses its own network and volumes. The three service ports are published on loopback.

```powershell
docker compose -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml up -d --build --wait --wait-timeout 240 telemetry-collector detection-engine agent-orchestrator
node scripts/smoke-pipeline.mjs
```

To include the dashboard, start it against the same project in a second PowerShell terminal.

```powershell
cd frontend
npm.cmd install
$env:DETECTION_ENGINE_URL = 'http://127.0.0.1:18004'
$env:AGENT_ORCHESTRATOR_URL = 'http://127.0.0.1:18005'
npm.cmd run dev -- --hostname 127.0.0.1 --port 13000
```

From `aegis-ai`, set `$env:AEGIS_SMOKE_DASHBOARD = '1'` before running `node scripts/smoke-pipeline.mjs` to include the dashboard and its API routes. The script submits fabricated authentication records, checks source event IDs and incident links, and verifies a simulated response task stays pending without approval.

The local review flow records a reviewer name supplied at approval time. Response handlers in this environment simulate actions.

From `aegis-ai`, stop and remove the test containers and network with `docker compose -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml down`. The project volumes can be reused for another run.
