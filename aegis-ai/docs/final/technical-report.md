# Project Aegis · Technical report

## Abstract and objective

Project Aegis is a local security operations prototype for two fictional business applications. It demonstrates how normal application activity and predefined synthetic security events flow through a common security pipeline. The SOC preserves evidence lineage, measures detection behavior, constructs incident timelines, and requires an authenticated reviewer before a simulated response. The project contribution is the integration and repeatable evaluation of those components in one isolated academic lab.

## Problem statement and research contribution

Small applications emit inconsistent operational records, and an alert alone often cannot establish what happened or whether a response is justified. Aegis uses a versioned application event schema, stable occurrence identities, and correlation to connect rule findings to actual source events. It compares supervised and unsupervised anomaly detectors against an application rule baseline and separately evaluates incompatible public network flows. The investigation and approval stages preserve uncertainty and track which actions were proposed, rejected or simulated. Unsuccessful ML experiments are retained to make the operational limits visible.

## As-built architecture

| Component | Implementation |
|---|---|
| Monitored applications | Field Supply storefront and Employee Management Portal use Node.js, separate SQLite stores, registered application identity and the shared persistent telemetry outbox. |
| Ingestion | FastAPI telemetry collector validates events, keeps occurrence identity, normalizes fields and writes to Elasticsearch and Kafka. |
| Detection | FastAPI detection consumes normalized events, claims application occurrences in PostgreSQL, applies Sigma rules, and correlates qualifying alerts. The application model records advisory evidence. |
| Investigation | The agent orchestrator runs eight typed LangGraph stages. PostgreSQL stores investigation identity, history, reports and response transitions. |
| Retrieval | Elasticsearch stores versioned guidance vectors and bounded historical lab cases. The retriever limits historical references to the same monitored application. |
| Explanations | Deterministic statements use verified alert facts and vetted references. Optional local Ollama selects a recorded finding and an existing reference through a validated schema. |
| Approval | Gateway validates signed sessions, checks Redis revocation and reads active roles from PostgreSQL. The Response Center and response API enforce reviewer approval before a simulation claim. |
| Presentation | The Next.js SOC exposes app health, logs, Simulation Engine, detection rules, alerts, incidents, agent history, knowledge, reports and measured ML evaluation. |

```mermaid
flowchart LR
  Store[Field Supply] --> Outbox[Separate application outboxes]
  Portal[Employee Portal] --> Outbox
  Outbox --> Collector[Telemetry collector]
  Simulator[Predefined simulator] --> Collector
  Collector --> ES[(Elasticsearch events)]
  Collector --> Kafka[Kafka normalized events]
  Kafka --> Detect[Sigma and correlation]
  Detect --> Shadow[Advisory application scores]
  Detect --> Pg[(PostgreSQL alerts and receipts)]
  Detect --> Incident[Kafka incidents]
  Incident --> Graph[LangGraph investigation]
  ES --> Graph
  Shadow --> Graph
  Graph <--> KB[(Elasticsearch knowledge vectors)]
  Graph --> Reports[(Reports and response proposals)]
  Gateway[Gateway and Redis] --> Review[Authenticated reviewer]
  Review --> Reports
  Reports --> Sim[Mock execution and audit]
  Reports --> SOC[Next.js SOC]
  Sim --> SOC
```

The simulator writes input fixtures through the same collector and Kafka path as real application activity. A simulation ID correlates its events only within that run. The ML shadow observations remain separate from the alert and response triggers. The optional graph, standalone timeline and copilot services are outside the verified presentation profile. Their legacy pages are retained and their navigation is opt-in.

## Agent workflow and evidence

```mermaid
flowchart LR
  Monitor --> Verify{Registered asset?}
  Verify -- yes --> Logs[Log processing]
  Verify -- no --> Report
  Logs --> Detection
  Detection --> Investigation
  Investigation --> Knowledge[Knowledge retrieval]
  Knowledge --> Explanation
  Explanation --> Evidence{Verified event links?}
  Evidence -- yes --> Recommend[Response recommendation]
  Evidence -- no --> Report[Reporting]
  Recommend --> Report
```

Monitoring verifies the committed incident, asset and application. Log processing reads normalized records and keeps their identifiers and original timestamps. Detection separates stored Sigma findings from advisory scores. Investigation links related alerts and orders events chronologically. Knowledge retrieval uses a fixed six-concept embedding, cosine similarity, curated guidance and scoped laboratory references. Explanation uses verified outcomes and distinguishes observed activity from unverified intent or compromise. The response stage selects an existing playbook, requires verified evidence and creates a proposal for human review. Reporting links evidence, explanation, knowledge, recommendation and the current response record.

Durable work history captures attempt status, output, duration and retry outcome. An advisory lock and unique incident identifier coordinate worker re-entry, so one duplicate event cannot create a duplicate workflow. If retrieval fails, the report retains the available evidence and marks the limitation. Retrieved text cannot change approval policy. A model can prioritize a finding and reference using schema-checked indices. It cannot create evidence, select execution actions or authorize a response.

## Data and security boundaries

- **Elasticsearch** stores normalized application events. The knowledge index stores only vectors and scope identifiers; citations resolve to canonical local guidance or earlier reports.
- **PostgreSQL** holds application receipt identity, alerts, incidents, simulation plans and dataset snapshots, ML observations, agent attempts, response proposals and an append-only response audit. The final benchmark adds a simulation-only timing table without modifying the earlier rows.
- **SQLite** holds separate business fixtures, sessions and persistent telemetry queues for the two applications. **Redis** holds Gateway revocation state.
- **Authorization** uses analyst, reviewer and administrator permissions from Gateway. The execution guard uses a row lock and authenticated approval. A duplicate click yields one execution. Rejection and lost authorization produce no action. The executor records laboratory results only.
- **Submission hygiene** keeps business databases, credentials, session tokens, environment files and raw private exports outside the archive. The packaged synthetic dataset explicitly excludes live events. Example reports use controlled runs and omit reviewer account identifiers from their audit excerpts.

## ML methodology and evaluation

The [final ML report](ml-results.md) consolidates the saved application and public-network experiments with retained class counts, metrics and confusion matrices. The [Milestone 5 methodology](../../scripts/ml-evaluation.md) documents grouped partitioning, duplicate removal, class weighting, validation selection, artifact metadata and the distinct network schema. [Milestone 7](../../scripts/response-lab.md) documents the independent refinement. Its validation threshold did not generalize to the held-out operating point. The original application model remains shadow-only and the public network benchmark model remains offline.

## Reproduction, performance and verification

Use [Windows startup](startup.md), then follow the [college demonstration runbook](college-demo.md). The [performance report](performance.md) defines the timestamp boundaries and reports observed laboratory results. The synthetic sample dataset and example reports are generated by the evaluation script, and their original run and event IDs remain traceable in the live lab.

The regression program covers the prior 297 tests across the application, collector, detector, orchestration and authorization suites. The browser walkthrough checks the connected SOC and both monitored applications. The integration checks exercise normal controls, occurrence deduplication, incident attribution, history, curated citation resolution, authenticated simulation and JSON/JSONL/CSV exports. The optional Ollama runtime and model were installed separately. Two timed cold-load attempts failed on the available machine, so the tested demonstration uses deterministic explanations.

## Limitations and future scope

Aegis is an academic prototype on one laptop. Fixed synthetic fixtures and a modest public-flow sample cannot establish production performance. The application model has a substantial false-positive rate; the public selected model missed held-out anomalies. Historical vector retrieval uses a small curated vocabulary and constrained scope. Local analyst sessions and a loopback network are not an enterprise deployment, and response evaluation measures simulated effects. The prototype has no production threat-intelligence feeds or real containment actions in the verified profile. Future work includes broader labeled event coverage, independent network captures, calibrated models, case-specific retrieval evaluation, production identity federation, service hardening and measured scaling.
