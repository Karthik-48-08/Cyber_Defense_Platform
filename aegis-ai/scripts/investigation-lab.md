# Milestone 6 · Multi-agent investigation

## Architecture

The collector owns telemetry validation and normalization. Elasticsearch stores normalized events. Kafka delivers them to the detector, which already correlates alerts and publishes committed incident IDs. Application identity comes from the monitored registry, and the existing application occurrence receipts still deduplicate delivery. Normal simulation controls produced no incidents and therefore queued no investigation.

```mermaid
flowchart LR
  Apps[Field Supply and Employee Portal] --> Collector
  Simulator --> Collector
  Collector --> Events[(Elasticsearch events)]
  Collector --> Telemetry[Kafka normalized telemetry]
  Telemetry --> Detector[Sigma and ML shadow]
  Detector --> Incidents[Kafka incidents]
  Incidents --> Queue[(PostgreSQL investigations)]
  Queue --> Graph[Existing orchestrator LangGraph service]
  Events --> Graph
  Detector --> Graph
  Graph <--> Knowledge[(Elasticsearch knowledge vectors)]
  Graph --> History[(PostgreSQL history and reports)]
  Graph --> Approval[Existing pending-approval tasks]
  Approval --> Simulated[Existing simulated executor]
  History --> SOC[Agent Activity and Incidents]
  Approval --> SOC
```

The existing orchestrator response graph, playbooks, PostgreSQL task schema and approval routes remain in service. Kafka now hands monitored-application incidents to the persisted investigation graph. Other incidents retain their existing path. The knowledge graph service provides Neo4j relationship views and timelines, while the threat intelligence service handles IOC enrichment and polling. Neither is needed for the two-application scenario because the authoritative event joins are already available locally. The existing copilot retrieves chat context and remains separate from the incident workflow. This lab starts neither the external IOC poller nor a new service.

```mermaid
flowchart TD
  Monitoring --> Scope{Verified monitored asset?}
  Scope -- yes --> Logs[Log Processing]
  Scope -- unavailable --> Report
  Logs --> Detection[Threat Detection]
  Detection --> Investigation
  Investigation --> Knowledge[Knowledge and RAG]
  Knowledge --> Explanation
  Explanation --> Evidence{Investigation available?}
  Evidence -- yes --> Response[Response Recommendation]
  Evidence -- unavailable --> Report
  Response --> Report[Reporting]
```

| Agent | Responsibility |
|---|---|
| Monitoring | Reopen the committed incident and verify monitored assets, severity and run provenance. |
| Log Processing | Join incident alerts and receipt-backed events to normalized Elasticsearch documents. Keep original timestamps, IDs and validated application fields. |
| Threat Detection | Read stored Sigma alert records and separately attach matching application shadow observations. |
| Investigation | Build a chronological timeline and link confirmed event–alert pairs by event and asset. |
| Knowledge and RAG | Rank curated guidance and scoped historical laboratory cases and return their canonical reference IDs. |
| Explanation | Explain recorded rule signals, cite evidence and guidance, and separate observed outcomes from unverified intent or impact. |
| Response Recommendation | Use existing triage and playbook selection, require verified event linkage, and create a supervised simulation-only proposal. |
| Reporting | Persist the incident report and expose JSON export. Resolve linked approval and simulated action status when serving the report. |

The queue has one PostgreSQL row per incident. Kafka commits the consumed offset after enqueue succeeds. A per-incident advisory lock guards execution. Independent audit transactions persist stage status, duration, structured output and failure or retry details. Selected read stages retry once; a recoverable degraded or failed run can be queued again from Agent Activity, up to three generations. Retries preserve stage history and reuse the linked response task. The SOC workflow never invokes the executor. The existing approval endpoint requires recorded approval before the simulated executor can run.

## Retrieval and explanation

- **Embedding** uses a versioned six-dimensional local concept encoder, with fixed synonym sets for authentication, authorization, traffic, data access, evidence and response. For example, “sign in” and “authentication” share an embedding. It uses no pretrained embedding service.
- **Vector database** is the existing Elasticsearch 8.11.3 instance. The `aegis-investigation-knowledge-v1` index stores only vectors and scopes. Search applies an application filter and a cosine threshold of 0.15. It returns up to three references and reserves room for curated guidance when historical cases are available. Citation text comes from the canonical local catalog or a bounded summary of a prior verified simulation report. Prior reports are considered from the 30 most recently updated eligible investigations.
- **Explanation model** is deterministic in the lab. The optional existing local Ollama endpoint can prioritize an already-grounded finding when `INVESTIGATION_LLM_ENABLED=true` is configured on the orchestrator and the configured `OLLAMA_MODEL` is available. The isolated Compose overlay sets this option to false. Model output is limited to an in-range finding index; policy and evidence stay in code. A failed or invalid model call records a limitation and uses the deterministic explanation.
- **Data protection** restricts inputs to known operations, types, outcome values, identifiers and counts. Raw text, free-form alert evidence, document payload text from the vector database, credentials and tokens stay outside the report and optional model prompt. Guidance supplies context for analyst review. Incident facts come from stored alerts and normalized source records.

## Startup and verification

Start the existing lab and both applications using the [simulation lab runbook](simulation-lab.md). Retain `AEGIS_SIMULATION_LAB=1` and optionally `AEGIS_ML_SHADOW=true` when recreating the isolated services. The base Compose project supplies the internal detection and Elasticsearch URLs. This milestone adds tables on orchestrator startup and creates the Elasticsearch knowledge index during retrieval.

```powershell
node scripts/smoke-investigation.mjs
docker exec aegis-pipeline-test-agent-orchestrator-1 python -m pytest -q
docker exec aegis-pipeline-test-detection-engine-1 python -m pytest -q
npm.cmd --prefix frontend run type-check -- --incremental false
```

| Surface | Local address |
|---|---|
| Agent Activity | http://127.0.0.1:13000/agent-activity |
| Incidents | http://127.0.0.1:13000/incidents |
| Simulation Engine | http://127.0.0.1:13000/simulator |
| Field Supply | http://127.0.0.1:13010 |
| Employee Management Portal | http://127.0.0.1:13020 |
| Collector | http://127.0.0.1:18002 |
| Detection API | http://127.0.0.1:18004 |
| Orchestrator API | http://127.0.0.1:18005 |

## Example from the lab

Field Supply investigation `26e8b3a1-816a-4a3c-80c6-981bfe85d6ac` recorded four chronological source events, including two matching Sigma authentication alerts. Its explanation described the recorded rate-limit outcomes, cited `auth-review-v1`, and left account compromise unverified. Advisory application ML scores remained separate. The response proposal was pending approval with zero actions. The portal's data-access investigation independently retrieved `data-review-v1`. [Field Supply JSON report](http://127.0.0.1:18005/api/v1/investigations/26e8b3a1-816a-4a3c-80c6-981bfe85d6ac/report?download=true) · [Employee Management Portal JSON report](http://127.0.0.1:18005/api/v1/investigations/168b74c9-7a0e-468f-bd70-c4308e9f0813/report?download=true)

The regression run passed 155 detection, 113 orchestrator, 14 collector, six storefront and five portal tests. The SOC TypeScript check and the existing storefront, multi-application, simulation and approval-gate smoke checks passed. Chrome displayed persisted stage records, citations, the application filter and the incident report export. The new investigation smoke verified eight stages per application, original event lineage, normal controls, duplicate event handling, and rejection of unapproved execution.

## Limits

The local vector vocabulary is deliberately narrow and was evaluated on two controlled scenarios with mocked failure and untrusted-content cases. Optional Ollama was disabled for local end-to-end verification, so the model-controlled emphasis path was exercised with a mocked endpoint. For non-simulated application incidents the timeline starts from alert-linked event IDs, so surrounding events without alert links may be absent. Workflows do not backfill earlier incidents automatically. Authenticated reviewer identity and production authorization remain outside this milestone. The local UI and recovery endpoints are intended for the loopback lab.
