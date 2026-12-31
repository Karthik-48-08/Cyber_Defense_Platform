# Milestone 8 verification and file inventory

The isolated deterministic benchmark completed six anomalous runs, three per application, and two normal control runs. Each anomaly completed eight agent stages, resolved the expected curated citation, passed authenticated review and exported a simulated response report. Each normal control produced four processed events and zero alerts or incidents. The [performance report](performance.md) defines and reports the timestamp intervals. [Field Supply example](report-fallback-aegis-demo-store.json) · [Employee Portal example](report-fallback-aegis-employee-portal.json) · [Synthetic-only data](synthetic-fallback.zip)

Chrome verified the Overview, Applications, Simulation Engine, Security Logs, Alerts, Incidents, Agent Activity, Response Center, Knowledge Base, ML Evaluation, Reports, and Detection Rules. It rendered application- and run-scoped records, a live-backed service overview and a completed report with a simulated action outcome and export link. Both monitored app surfaces responded in the same browser run.

| Regression suite | Passed |
|---|---:|
| Detection Engine | 155 |
| Agent Orchestrator | 117 |
| Telemetry Collector | 14 |
| Field Supply | 6 |
| Employee Management Portal | 5 |
| **Total** | **297** |

The separate orchestration fallback check passed against a configured model endpoint returning HTTP 503. The complete detector suite passed after freeing Ollama memory. The frontend TypeScript check ran separately from the application and backend suites.

Windows Start and Health passed using the existing project and retained volumes. The revised Gateway image also built separately. The local Gateway, collector, detector, orchestrator, Elasticsearch, Kafka, PostgreSQL, Redis and ZooKeeper recovered after the model load test. No valid live Ollama inference completed. The model volume remains installed and the optional container is stopped to keep the lab stable.

The storefront, multi-application, pipeline and simulation checks passed. A transient Elasticsearch search response interrupted the first multi-application check in the final batch. The separate rerun passed both applications with bounded read-only polling retries. The simulation check verified all ten app/scenario pairs and exported a separate 301-row snapshot. That mixed live-and-synthetic snapshot remains private to the lab. The submission contains the synthetic-only benchmark fixture ZIP.

A portal investigation withheld its proposal when source events could not be verified during the stress run. A controlled retry after evidence search recovered kept the same incident, recorded a new generation and produced a proposal that still required reviewer approval. The retrieval check also verified eight canonical guidance citations and eight same-application historical references.

The final isolated investigation rerun passed all eight stages and verified deduplication for both applications. The final response smoke passed anonymous and analyst denial, reviewer attribution, concurrent-approval deduplication, one simulated execution per approved application case, report export, rejection and token revocation. The ML smoke passed Sigma-only, ML-only and combined shadow-evidence checks. Running the smokes serially keeps their controlled workloads and observations easier to reproduce on this machine.

## Created files

| Path | Purpose |
|---|---|
| `scripts/init-lab-auth.mjs` | Create local fictional credentials once, without printing values. |
| `scripts/lab.ps1` | Windows startup, health check and volume-preserving shutdown. |
| `infrastructure/docker/init-lab-topics.sh` | Skip already-provisioned topics and create only missing topics. |
| `scripts/evaluate-lab.mjs` | Measure and verify both applications through authorized simulated response. |
| `scripts/verify-final-browser.mjs` | Reproduce the Chrome verification against measured cases. |
| `scripts/package-submission.mjs` | Create an allowlisted ZIP and check archive contents and credential exclusions. |
| `docs/final/technical-report.md`, `startup.md`, `college-demo.md`, `ml-results.md`, `performance.md`, `verification.md` in `docs/final/` | Technical architecture, installation, 12-minute demo sequence, model results, latency metrics and verification. |
| `docs/final/performance-fallback.json`, `report-fallback-aegis-demo-store.json`, `report-fallback-aegis-employee-portal.json`, `synthetic-fallback.zip` in `docs/final/` | Measured event- and workflow-level samples, redacted reports and synthetic-only dataset. |
| `.lab-runtime/aegis-submission.zip`, `.lab-runtime/submission-files.txt` | Local submission and verified member manifest. |

## Modified files

| Path | Purpose |
|---|---|
| `.gitignore`, `README.md` | Ignore local runtime artifacts and lead to the final verified documentation. |
| `infrastructure/docker/compose.pipeline-test.yml` | Isolated Kafka initialization, optional model configuration and Gateway signing-key requirement. |
| `services/gateway/Dockerfile`, `services/gateway/pyproject.toml` | Install declared Gateway build dependencies directly. |
| `services/gateway/app/config.py`, `services/gateway/app/main.py` | Reject an unconfigured isolated Gateway signing key. |
| `services/detection-engine/app/models.py`, `services/detection-engine/app/kafka.py`, `services/detection-engine/app/simulation/engine.py` | Persist and expose synthetic detector timing without changing previous run rows. |
| `services/agent-orchestrator/app/graph/investigation.py`, `services/agent-orchestrator/app/graph/evidence.py`, `services/agent-orchestrator/tests/test_investigation.py` | Bound local model requests, record timing when available, retry a transient evidence lookup and verify fallback when a configured model endpoint is unavailable. |
| `frontend/app/layout.tsx`, `frontend/app/logs/page.tsx`, `frontend/app/alerts/page.tsx`, `frontend/app/rules/page.tsx`, `frontend/app/agent-activity/page.tsx`, `frontend/app/reports/page.tsx` | Keep navigation local and connected, label synthetic evidence, and report authorization, loading and error states. |
| `scripts/smoke-response.mjs`, `scripts/smoke-simulation.mjs`, `scripts/smoke-multi-application.mjs`, `scripts/smoke-investigation.mjs` | Provision fictional accounts, isolate correlation checks and verify detector exports without development proxy timeouts. |

Existing database volumes, source files and model evaluation artifacts were preserved.
