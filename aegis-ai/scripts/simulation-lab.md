# Milestone 4 — Central Simulation Engine

The SOC Simulation Engine sends predefined data fixtures for the two registered local applications through the same collector, Elasticsearch, Kafka, detection, incident, and orchestration path as normal activity. A fixture is a structured event record. The simulator contacts only its configured lab collector. Application selection controls the registered identity carried by the records.

## Start the lab

From `aegis-ai`, start the isolated Compose project with explicit simulation opt-in. Continue to pass `AEGIS_SIMULATION_LAB=1` when updating this Compose project. Existing named volumes are reused.

```powershell
$env:AEGIS_SIMULATION_LAB = '1'
docker compose -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml up -d --build --wait --wait-timeout 360 telemetry-collector detection-engine agent-orchestrator
```

Run the existing application startup commands in separate terminals.

```powershell
npm.cmd --prefix monitored-store start
npm.cmd --prefix employee-portal start
```

Start the SOC from `aegis-ai/frontend`.

```powershell
$env:TELEMETRY_COLLECTOR_URL = 'http://127.0.0.1:18002'
$env:DETECTION_ENGINE_URL = 'http://127.0.0.1:18004'
$env:AGENT_ORCHESTRATOR_URL = 'http://127.0.0.1:18005'
$env:NEXT_TELEMETRY_DISABLED = '1'
npm.cmd run dev -- --hostname 127.0.0.1 --port 13000
```

| Surface | Local URL |
| --- | --- |
| Simulation Engine | `http://127.0.0.1:13000/simulator` |
| Monitored applications | `http://127.0.0.1:13000/applications` |
| Field Supply | `http://127.0.0.1:13010/` |
| Employee Management Portal | `http://127.0.0.1:13020/` |

The isolated override publishes the relevant service ports on loopback. The runner is off by default and requires the lab collector origin and disabled LLM validation. The runner has a three-active-run limit. Its start API accepts only a registered application ID, a fixed scenario, and a bounded integer seed.

## Scenarios and run progress

Each recipe generates four application events. Markers identify the run for investigation and export. The fixture’s expected labels stay in a separate database field and do not enter ingestion or detection.

| Scenario | Event inputs |
| --- | --- |
| Normal activity control | Successful sign-in, routine application reads and updates, and sign-out |
| Authentication anomaly | Ordinary sign-in controls and throttling observations |
| Denied access | Normal controls and denied administrative operations appropriate to the selected application |
| Abnormal traffic | Application request-count summaries with ordinary and elevated counts |
| Suspicious data access | Record-count summaries with ordinary and elevated counts |

Queued and running rows are stored in PostgreSQL. An ingestion acknowledgment indicates Elasticsearch indexing and Kafka publication. Detection commits a receipt per application, asset, and occurrence in the same transaction as resulting alerts. Run summaries count those receipts and query the stored alerts and incidents. Synthetic correlation uses a run-specific bucket, so nearby application activity and other runs have separate incident groups. The SOC links run events to alert source IDs and shows agent tasks by their actual incident IDs.

Completed means every planned occurrence was processed by detection. Partially processed means the run stopped with some confirmed progress. Failed means it stopped without confirmed progress. A graceful shutdown or restart reconciles interrupted runs from durable acknowledgments and receipts. Late delivery can update historical counts after a run reaches its deadline. A completed normal control can report zero alerts and zero incidents.

Use the run’s **View in application security** link or enter its ID in the Applications filter. The combined view also accepts the run ID with either application or both selected. Lab records carry an origin link to their run, and regular application activity has its own origin label.

## Dataset snapshots

In **Dataset snapshots**, select whether to include recent live activity and whether to scope the capture to the selected run. Capture a snapshot, then choose **Export JSONL** or **Export CSV**. Each download is a ZIP with `events`, `labels`, `schema.json`, and `manifest.json`.

| Group | Fields |
| --- | --- |
| Event metadata | `event_id`, `occurrence_id`, `simulation_run_id`, `timestamp`, `application_id`, `asset_id`, `category`, `event_type`, `operation`, `outcome` |
| Training allowlist | `category`, `operation`, `outcome`, `request_count`, `record_count` under `features` in JSONL and with a `feature_` prefix in CSV |
| Separate labels | `event_id`, `occurrence_id`, `expected_class`, `expected_incident_group`, `split_group` |
| Manifest | Dataset version and ID, capture timestamp, sample counts, class and application distributions, duplicate count, scenario seeds and fixture versions |

A capture includes processed synthetic occurrences from up to 50 finished runs. The optional live sample includes up to 500 existing application documents from the preceding 24 hours and assigns them `unlabeled` ground truth. Expected incident groups are fixture labels. The SOC shows observed incident IDs independently. Each snapshot is immutable, and the same snapshot and export format produce a repeatable bundle.

The fixture version, target, scenario, and seed reproduce the feature pattern. New runs receive fresh run IDs, occurrence IDs, and timestamps. Preserve `split_group` when building future splits. All events of a synthetic run share one group, and live samples are grouped by application asset and UTC day. Use the feature allowlist for future model input. Scenario names, seeds, identifiers, run metadata, and expected labels serve provenance or split management.

## Tests and limits

From `aegis-ai`, with the lab and SOC running:

```powershell
node scripts/smoke-simulation.mjs
node scripts/smoke-monitored-store.mjs
node scripts/smoke-multi-application.mjs
$env:AEGIS_SMOKE_DASHBOARD = '1'
node scripts/smoke-pipeline.mjs
```

The simulation smoke test runs all five scenarios for both applications, repeats one delivered occurrence, and checks the observed counts, traces, and both export formats. It requires some existing live application telemetry for the mixed snapshot check. The Field Supply and cross-application smoke checks can provide that live sample in a new lab.

### Verified local run

The five-scenario matrix processed 20 events for each application. Each application produced 8 alerts and 4 correlated incidents. The two normal controls processed 4 events each and produced zero alerts and incidents. The replay returned the same event ID on two repeated submissions, with 4 unique processed events, 2 alerts, and 1 incident for that run afterward.

Snapshot `12191878-de1a-4057-b0d1-07ae83796453` contains 109 rows. It has 69 unlabeled live rows, 24 synthetic normal rows, and 4 rows in each of the four synthetic anomaly classes. Both JSONL and CSV bundles passed export checks. Headless Chrome started an Employee Management Portal normal control and displayed its zero-alert result. It also verified a Field Supply traffic run, an associated agent task, dataset controls, and the run filter in the individual and combined SOC views.

The verification passed 276 tests across detection (144), orchestration (107), telemetry (14), Field Supply (6), and the employee portal (5). The SOC TypeScript check and all four live smoke scripts passed. The isolated services were healthy and each application reported an empty telemetry queue at the final check.

Synthetic fixture detection uses Sigma, with run-isolated correlation and the existing simulated response workflow. Synthetic fixtures bypass the live ML training buffer. Kafka delivery remains at least once. Stable application documents, consumer receipts, and dataset grouping protect the relevant persistence paths from retry duplicates. Existing untracked historical deliveries remain in the lab. A prolonged downstream outage can interrupt a run. Agent tasks can appear after detection finishes, and indexed events may take an Elasticsearch refresh to become searchable. The local collector and SOC retain the lab trust boundary, and response handlers remain simulated.
