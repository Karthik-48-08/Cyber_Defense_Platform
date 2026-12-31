# Field Supply monitored storefront

Field Supply is a local e-commerce demo for Project Aegis Milestone 2. It has four fictional products, registration and sign-in, a persistent shopping bag, and mock checkout. Use a fictional `@example.test` email. Account passwords are created at registration. Mock checkout uses an empty request body and collects no payment or shipping information.

## Startup

The Windows examples run from `aegis-ai`. Use Docker Desktop with Compose, Node.js 22.13 or later with `node:sqlite`, and the existing SOC frontend dependencies.

```powershell
docker compose -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml up -d --build --wait --wait-timeout 240 telemetry-collector detection-engine agent-orchestrator
```

Start the storefront in a second terminal. It needs no npm dependencies.

```powershell
cd monitored-store
npm.cmd start
```

Start or reload the SOC dashboard in a third terminal. Reuse the existing SOC port so the baseline and storefront smoke tests use the same dashboard.

```powershell
cd frontend
npm.cmd install
$env:TELEMETRY_COLLECTOR_URL = 'http://127.0.0.1:18002'
$env:DETECTION_ENGINE_URL = 'http://127.0.0.1:18004'
$env:AGENT_ORCHESTRATOR_URL = 'http://127.0.0.1:18005'
$env:NEXT_TELEMETRY_DISABLED = '1'
npm.cmd run dev -- --hostname 127.0.0.1 --port 13000
```

| Service | Local address |
| --- | --- |
| Field Supply | `http://127.0.0.1:13010` |
| Central SOC | `http://127.0.0.1:13000` |
| Telemetry collector | `http://127.0.0.1:18002` |
| Detection engine | `http://127.0.0.1:18004` |
| Agent orchestrator | `http://127.0.0.1:18005` |

The storefront binds to IPv4 loopback. `STORE_PORT` changes its port, `STORE_DATABASE` changes the SQLite path, and `AEGIS_COLLECTOR_URL` selects a loopback HTTP collector origin. Defaults are port `13010`, `monitored-store/.data/store.sqlite`, and `http://127.0.0.1:18002`. The storefront health endpoint shows its identity and the size of its undelivered telemetry queue.

## Data path

1. The storefront handles requests server-side. It records catalog reads, registration, sign-in, sign-out, cart updates, and checkout using its fixed application and asset identity. Event fields are an occurrence ID, UTC timestamp, application ID, environment, category, operation, and outcome. Request bodies, email addresses, passwords, session cookies, order IDs, and payment data are excluded.
2. The event is written to the SQLite delivery queue and sent to the existing collector. An application event is acknowledged after successful Elasticsearch indexing and Kafka publication. Delivery failures are retried with backoff. Existing telemetry formats keep their previous acknowledgment behavior.
3. Detection consumes the normalized Kafka topic. The storefront's Sigma rule matches only rate-limited sign-ins for the registered asset.
4. The SOC loads the registry from detection and reads recent storefront events from the collector’s Elasticsearch search. Its storefront alert link filters detection records by the same asset ID. The registry is `services/detection-engine/app/monitored_applications.json` relative to `aegis-ai`.

## Tests

Run from `aegis-ai` with the local services above for the smoke tests.

```powershell
npm.cmd --prefix monitored-store test
docker compose -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml exec -T telemetry-collector python -m unittest discover -s tests/unit -p test_application_events.py
node scripts/smoke-monitored-store.mjs
$env:AEGIS_SMOKE_DASHBOARD = '1'
node scripts/smoke-pipeline.mjs
```

The storefront smoke test checks registration, sign-in, cart totals, checkout, and sign-out with fictional data. A separate QA account identifier uses a bounded set of rejected sign-in fixtures to verify the store’s throttle. The test matches the resulting SOC alert to the normalized event ID and occurrence ID. The app's in-memory rate limits apply to repeated test runs as they do to other local traffic.

## Lab limits

- SQLite is a single-process demo store. The local HTTP session cookie is HttpOnly and SameSite Strict. External deployment, TLS, and public authentication infrastructure are outside this milestone.
- The telemetry queue provides at-least-once delivery. A lost receipt can cause another Kafka delivery of the same occurrence. Elasticsearch uses a stable document ID. The queue can grow during an extended outage.
- The registry is declarative. The collector receives local lab traffic without authenticated producer identities. The SOC response workflow stays simulated and its existing approval gate remains in place. Authenticated reviewer identity and authorization are required before enabling real response execution.
