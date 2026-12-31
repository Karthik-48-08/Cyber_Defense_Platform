# Milestone 3 — Multi-application monitoring

The Employee Management Portal and Field Supply run as separate applications. They have different SQLite databases, session cookies, application IDs, and asset IDs. The employee portal provides an authenticated profile and department directory, lets employees submit and track leave, and lets administrators review and decide pending requests. All seeded accounts and employee records are fictional.

## Start the lab

Run these commands from `aegis-ai` in separate PowerShell terminals. Use Docker Desktop with Docker Compose and Node.js 22.13 or later.

```powershell
docker compose -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml up -d --build --wait --wait-timeout 360 telemetry-collector detection-engine agent-orchestrator
```

```powershell
npm.cmd --prefix monitored-store start
```

```powershell
npm.cmd --prefix employee-portal start
```

```powershell
cd frontend
npm.cmd install
$env:TELEMETRY_COLLECTOR_URL = 'http://127.0.0.1:18002'
$env:DETECTION_ENGINE_URL = 'http://127.0.0.1:18004'
$env:AGENT_ORCHESTRATOR_URL = 'http://127.0.0.1:18005'
$env:NEXT_TELEMETRY_DISABLED = '1'
npm.cmd run dev -- --hostname 127.0.0.1 --port 13000
```

| Surface | Address |
| --- | --- |
| Field Supply | `http://127.0.0.1:13010/` |
| Employee Management Portal | `http://127.0.0.1:13020/` |
| SOC dashboard | `http://127.0.0.1:13000/` |
| Combined application security view | `http://127.0.0.1:13000/applications` |
| Collector, detection, orchestrator | `127.0.0.1:18002`, `127.0.0.1:18004`, `127.0.0.1:18005` |

On its first startup the portal writes its fictional demo sign-in details to `employee-portal/.data/demo-accounts.json`. Open that ignored file privately to sign in. The portal creates separate employee and administrator accounts and stores password hashes in `employee-portal/.data/portal.sqlite`. Keep the account file together with its database. `EMPLOYEE_DATA_DIR` sets their directory, and `EMPLOYEE_PORT` sets the portal port. If a port is changed, pass `EMPLOYEE_PORT` or Field Supply’s `STORE_PORT` to the SOC process as well so the server-side health check follows the custom port. Both applications accept a loopback `AEGIS_COLLECTOR_URL` and default to `http://127.0.0.1:18002`.

## Data and investigation flow

- The monitored application registry is `services/detection-engine/app/monitored_applications.json`. Field Supply uses `aegis-demo-store` and `aegis-demo-store-local`. The portal uses `aegis-employee-portal` and `aegis-employee-portal-local`.
- Both applications enqueue allowlisted events in their own SQLite databases through `shared/application-telemetry.mjs`. The same application ID, asset ID, occurrence ID, UTC timestamp, category, operation, and outcome pass through the collector, Elasticsearch, Kafka, and detection. Events exclude user records, request bodies, employee and leave identifiers, login credentials, and session tokens.
- The employee portal’s scoped Sigma rule observes denied administrative leave decisions. Existing Field Supply detection continues to cover sign-in throttling. Both use the normal detection and incident correlation path.
- The SOC overview shows application availability and activity. **Applications** presents logs, alerts, and incidents for both assets or one selected asset. Event type and time scope all three feeds. Severity applies to alerts and incidents. An incident is included under an asset when it names that asset, and category filtering uses its linked alerts. The application health endpoint uses fixed loopback destinations from the registry and validates identity before reporting a service online.

## Tests and demonstration

```powershell
npm.cmd --prefix monitored-store test
npm.cmd --prefix employee-portal test
node scripts/smoke-monitored-store.mjs
node scripts/smoke-multi-application.mjs
$env:AEGIS_SMOKE_DASHBOARD = '1'
node scripts/smoke-pipeline.mjs
```

The combined smoke test reads the local demo account file internally. It visits the employee directory, creates and approves leave using the proper roles, submits a bounded denied-decision fixture with an employee account, and checks Field Supply’s local rate-limit fixtures. It verifies application attribution, timestamp and event ID lineage, incident links, and the SOC’s scoped filters. Test requests add synthetic records to the lab and are subject to its normal rate limits.

For a browser demonstration, open both applications. Sign into the employee portal as an employee, submit leave, then sign in as the administrator to review it. Open **Applications** in the SOC and switch between the two asset views and the combined view.

## Current limits

The apps are loopback-only and use local HTTP. The lab collector trusts local producers. Telemetry delivery is at least once, so a lost receipt can duplicate a Kafka delivery. SOC responses remain simulated and its existing approval gate continues to apply. Authenticated SOC reviewer identity and authorization remain prerequisites to real execution.

After a Docker Desktop interruption, ZooKeeper may wait for the old Kafka session to expire. If Kafka logs report an existing broker registration with a different session owner, wait for the expiry and rerun the startup command with the existing volumes.
