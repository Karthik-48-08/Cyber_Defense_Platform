# Milestone 7 · Authenticated simulated response and SOC hardening

## Authentication and response policy

Gateway validates the JWT signature and expiry, checks Redis revocation and rereads the current active account and role from PostgreSQL. The SOC login stores the access token in a SameSite Strict, HttpOnly cookie. The browser session API omits tokens from its response. The response service delegates identity checks to Gateway and rejects cookie-authenticated writes from outside the configured SOC origins. Set `SOC_SECURE_COOKIE=true` under HTTPS. Use `SOC_SESSION_ORIGINS` on the frontend and both backend services when changing the SOC origin. The loopback demo uses a short-lived access token; sign in again on expiry.

| Gateway role | SOC label | Permitted response operations |
|---|---|---|
| `soc_analyst` or `threat_hunter` | Analyst | Submit or inspect proposals and read audit history. |
| `soc_lead` | Reviewer | Analyst access plus approve, reject and claim an authenticated approval. |
| `admin` | Administrator | Reviewer access plus existing Gateway account management. |

Initial administrator password rotation is required. The response API ignores legacy caller-supplied reviewer fields. Approval identity comes from Gateway and is written as a stable actor UUID, username and role. New response proposals require review. Approval and the execution claim are saved while holding the task row lock. A second claim cannot replay a simulation. Failed or interrupted simulations are recorded and are ineligible for automatic replay. The audit records proposed, pending approval, approved, rejected, simulating, simulated execution and failed execution. Existing tasks may predate the audit table.

```mermaid
flowchart LR
  Gateway --> Reviewer[SOC reviewer session]
  Graph[LangGraph investigation] --> Proposed
  Proposed --> Pending[Pending approval]
  Reviewer --> Pending
  Pending --> Approved
  Pending --> Rejected
  Approved --> Claim[Locked simulation claim]
  Claim --> Simulated[Simulated execution]
  Claim --> Failed[Failed execution]
  Claim --> Audit[(Append-only response audit)]
  Simulated --> Report[Incident report]
  Rejected --> Report
  Failed --> Report
```

The approved path uses mock results. It omits generated reset-token values and sample log counts and avoids asset-discovery network lookups during execution. Successful simulations may synchronize the incident and alert status inside the existing lab database through Detection Engine. They do not change firewall rules, system accounts or endpoint configurations.

## Local startup

Keep the existing Compose volumes. From `aegis-ai`, configure a unique random JWT signing key, a temporary administrator password and fictional analyst/reviewer credentials in the ignored `.lab-auth/lab.env` file. The file takes these key names:

```text
AEGIS_LAB_JWT_SECRET
AEGIS_LAB_ADMIN_EMAIL
AEGIS_LAB_ADMIN_PASSWORD
AEGIS_LAB_ADMIN_ROTATED
AEGIS_LAB_ANALYST_PASSWORD
AEGIS_LAB_REVIEWER_PASSWORD
```

Generate distinct strong passwords and a high-entropy signing key. Passwords require a capital letter, a number and a minimum of 12 characters. The rotated bootstrap password also requires lower case and a symbol. The email default is `admin@aegis.example.com`. The isolated demo can use the already-installed Gateway image from the base stack:

```powershell
$env:AEGIS_SIMULATION_LAB = '1'
$env:AEGIS_ML_SHADOW = 'true'
$lab = @('--env-file','.lab-auth/lab.env','-p','aegis-pipeline-test','-f','infrastructure/docker/docker-compose.yml','-f','infrastructure/docker/compose.pipeline-test.yml')
docker tag docker-gateway:latest aegis-pipeline-test-gateway:latest
docker compose @lab up -d --no-build gateway redis telemetry-collector detection-engine agent-orchestrator
```

Start the apps and frontend using the [simulation lab startup](simulation-lab.md). The SOC Gateway proxy defaults to `http://127.0.0.1:18000`. The browser login is at `/login`; change the initial admin password before using the account. `node scripts/smoke-response.mjs` provisions the fictional analyst and reviewer through the authenticated Gateway API and verifies the full synthetic workflow. It reads credentials from the ignored file and prints only check outcomes.

| Local URL | Service |
|---|---|
| http://127.0.0.1:13000 | Central SOC |
| http://127.0.0.1:13000/tasks | Response Center |
| http://127.0.0.1:13000/reports | Investigation reports |
| http://127.0.0.1:13000/knowledge | Curated threat guidance |
| http://127.0.0.1:13000/ml | ML evaluation and refinement |
| http://127.0.0.1:13010 | Field Supply |
| http://127.0.0.1:13020 | Employee Management Portal |
| http://127.0.0.1:18000 | Gateway |
| http://127.0.0.1:18002 | Telemetry collector |
| http://127.0.0.1:18004 | Detection Engine |
| http://127.0.0.1:18005 | Agent Orchestrator |

The detector seeds the Rules catalog from the loaded Sigma files at startup and refreshes source metadata while preserving existing enablement, severity overrides and hit counts. Authenticated reviewer edits update the persisted catalog and the current detector policy. Run-context links carry the monitored asset and simulation ID into applications, logs, alerts and incidents. The Response Center and report links carry the incident ID.

## Evidence and knowledge

The lab evaluates existing scoped Elasticsearch cosine retrieval using the [Milestone 6 knowledge configuration](investigation-lab.md). The final verification checked canonical citations on eight application/category pairs, covering authentication, authorization, request volume and record counts for both applications. It also resolved eight historical references to reports from the same application. Structured explanation output now lets a configured model prioritize a verified finding and an existing document ID. It cannot add raw text, new facts, actions or citations. Invalid output and timeouts fall back to the deterministic explanation and record the limitation.

**Live Ollama was unavailable.** No local listener responded on port 11434 and no configured model was available. To verify a local installation, provision the desired model locally, set `AEGIS_LAB_LLM_ENABLED=true`, configure `AEGIS_LAB_OLLAMA_URL` to the reachable local Ollama origin and set `OLLAMA_MODEL`. Recreate the isolated orchestrator and check that a fresh investigation reports the named live model. The mock model tests only verify structured handling and grounding.

## Independent application ML refinement

The frozen Milestone 5 model artifacts and reports remain available. The experiment reuses the trained Logistic Regression and Random Forest candidates. It excludes every previously retained predictor vector and separates new seed-717 validation groups from the final test variation. The validation partition has 147 rows. The holdout has 296 rows including 102 normal events and independently perturbs count measurements across classes. Validation selected the Random Forest threshold of 0.555 under a 20% validation FPR ceiling. No policy was retuned after evaluating the holdout. The held-out recall gain was small, and both false-positive rate and F1 deteriorated. The active shadow model therefore stays on its original version. The network model stays offline because the local public data supplies no new independent capture for a promotion decision.

| Result | F1 | Recall | False-positive rate | TN / FP / FN / TP |
|---|---:|---:|---:|---|
| Milestone 5 original application holdout | 71.2% | 77.8% | 51.2% | 237 / 249 / 136 / 476 |
| Frozen baseline on new holdout | 76.1% | 78.9% | 53.9% | 47 / 55 / 41 / 153 |
| Refined policy on the same new holdout | 75.5% | 79.4% | 58.8% | 42 / 60 / 40 / 154 |

The reproducible output is `services/detection-engine/ml-artifacts/application-refinement.json`. Run `docker exec aegis-pipeline-test-detection-engine-1 python -m app.offline_ml.refine` to reproduce it. Latency is measured locally and can vary. This is a controlled synthetic comparison with shifted and imbalanced classes.

## Verification and limitations

```powershell
docker exec aegis-pipeline-test-agent-orchestrator-1 python -m pytest -q
docker exec aegis-pipeline-test-detection-engine-1 python -m pytest -q
npm.cmd --prefix frontend run type-check -- --incremental false
node scripts/smoke-response.mjs
node scripts/smoke-knowledge.mjs
```

The response smoke checks both applications, anonymous and analyst denial, cross-origin cookie rejection, spoofed reviewer fields, concurrent approval, an approved simulation, independent rejection, JWT revocation, and a JSON export. An isolated Gateway outage returned HTTP 503 before execution and normal authorization resumed after recovery. The knowledge check uses recent completed cases from the local simulator. Start the existing simulation smoke first on a fresh database so every application/category pair has a report.

The regression run passed 117 orchestrator, 155 detector, 14 collector, six Field Supply and five Employee Portal tests. Headless Chrome verified reviewer sign-in, the HttpOnly session, the incident-scoped response audit, report export, persisted ML refinement results and the knowledge catalog. The SOC health endpoint reported Gateway, collector, detector and orchestrator online.

The historical analytics and evidence views are local lab views. Production identity federation, authenticated audit-reader deployment controls beyond the local SOC role check, and network-model validation remain outside the demo configuration. The local knowledge page uses curated defensive documents and prior lab cases. External threat-intelligence polling was outside this verification.
