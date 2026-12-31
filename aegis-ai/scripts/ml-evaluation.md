# Milestone 5 · Machine learning training and evaluation

## Audit and design

The existing detector trains separate Isolation Forest models on rolling buffers by log type. The legacy feature extractor handles process, network, authentication, DNS and Windows events. Application events fell back to generic features that omit their operation, outcome and counters. The older `train_ml_model.py` utility sends artificial events through detection, uses no fixed seed or held-out split and can mix training traffic with normal telemetry. The online detector also permits explicit pickle-based persistence. Its existing behavior stays in use for its original callers.

The collector already validates application identity fields and count types and normalizes the event before sending it to Elasticsearch and Kafka. The consumer already uses an application receipt to deduplicate occurrences, and simulation events take the existing Sigma path without reaching the online learning buffer. The Milestone 4 export stores features and labels separately, but its synthetic controls are highly repetitive, and successful application actions sampled from Elasticsearch do not establish security ground truth.

Milestone 5 adds an offline, seeded trainer, two schema-specific model comparisons, and optional shadow scoring on canonical registered application events. The consumer commits and publishes existing detection results before asking the offline model for a score. Shadow observations use their own PostgreSQL table and read-only SOC endpoints. They retain source ID, occurrence and timestamp, application and asset IDs, simulation run ID where present, model version, feature evidence and linked Sigma alert IDs. Only the existing workflow creates alerts, incidents and response work. The isolated profile keeps response work simulated and subject to the existing approval path.

## Custom application data

The trainer expands both applications' seeded fixture plans with overlapping outcomes and counts, missing observations, and routine control rows based on the two applications' actual operation maps. There are five labels: normal activity, authentication anomaly, denied access, abnormal traffic and suspicious data access. The entire test family uses closer count distributions and more missing values. Run IDs are deterministic and belong to a single partition before deduplication.

The model receives category, operation, outcome, request count and record count. It uses catalogued operation/category pairs and validated nonnegative counts through 100,000. Identity, run metadata, timestamps, fixture markers, scenario names, and class labels are excluded from preprocessing and inference. Exact feature vectors are limited to one split. Canonical routine controls are reserved in training, followed by test, validation and training in duplicate precedence. Within that assigned split, one row per feature-and-label pair is retained, so identical evidence can still demonstrate ambiguous ground truth. Because the application ID is excluded from the feature fingerprint, cross-application duplicates favor the first registered application. Both applications remain represented in each split.

The companion snapshot `12191878-de1a-4057-b0d1-07ae83796453` contains 69 naturally generated, unlabeled events, 46 from Field Supply and 23 from the Employee Management Portal. They are excluded from every model fit and performance metric. The live smoke test checks new catalog and profile activity independently of that snapshot.

| Partition | Raw rows | Retained rows | Groups retained | Normal | Auth anomaly | Denied access | Abnormal traffic | Suspicious data access |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Train | 6,014 | 1,062 | 730 | 344 | 102 | 283 | 81 | 252 |
| Validation | 2,000 | 669 | 364 | 225 | 84 | 144 | 76 | 140 |
| Test | 2,000 | 1,098 | 446 | 486 | 150 | 158 | 132 | 172 |

## Official public network benchmark

The benchmark uses official CSE-CIC-IDS2018 processed CSV flow features from the Canadian Institute for Cybersecurity's AWS registry, accessed on 2026-12-30. Its CICFlowMeter data provides packet sizes and counts, interarrival and flow durations, TCP flags, directions, rates, and other network statistics. The download uses six predictor columns: protocol, flow duration, forward and backward packet counts, and forward and backward byte totals. It reads the provider's label independently and discards the rest, including timestamps and destination ports. The public benchmark uses network-flow inputs resembling the legacy detector's direction counts, duration and protocol. It has a different distribution, measurement window and schema from application telemetry. Both schemas have independent preprocessing and saved pipelines. The application Sigma rules are compared on application fixtures only. [Official data registry](https://registry.opendata.aws/cse-cic-ids2018/) · [CIC dataset documentation](https://www.unb.ca/cic/datasets/ids-2018.html)

The reproducible sampler reads 24 equally spaced 192 KiB windows per capture, taking up to 96 rows per window with a fixed seed. It omits partial and repeated header rows and records the source objects, ETags, sizes and sampled file checksums. The three capture days are entire split groups. Cross-partition feature deduplication uses the same precedence as above. Evaluation collapses the source labels to normal and anomaly, and reports detection recall for each original test label. This is a bounded sample with different anomaly families by capture day.

| Partition | Capture day | Raw sample distribution | Retained distribution | Retained rows |
|---|---|---|---|---:|
| Train | 2018-02-14 | 1,545 normal, 340 FTP-BruteForce, 419 SSH-Bruteforce | 1,344 normal, 5 FTP-BruteForce, 189 SSH-Bruteforce | 1,538 |
| Validation | 2018-02-15 | 2,208 normal, 96 DoS attacks-GoldenEye | 2,013 normal, 96 DoS attacks-GoldenEye | 2,109 |
| Test | 2018-02-16 | 1,048 normal, 968 DoS attacks-Hulk, 288 DoS attacks-SlowHTTPTest | 1,048 normal, 955 DoS attacks-Hulk, 18 DoS attacks-SlowHTTPTest | 2,021 |

## Training and metrics

All fitted preprocessing uses training rows. Categorical features get an explicit missing value and one-hot encoding with unknown categories ignored. Invalid numeric values become missing. Numeric features get median imputation, missingness indicators where learned in training, and standardization. The default training seed is 42, with 150 fixture runs per application and scenario in training and 50 each for validation and test.

- Logistic Regression uses balanced class weights, the default L2 penalty and up to 1,000 iterations.
- Random Forest uses 120 trees, depth at most 12, at least four rows per leaf, and balanced bootstrap class weights.
- Isolation Forest reuses the existing 100-tree configuration and contamination parameter of 0.05. It fits on normal training rows and chooses its anomaly threshold using validation binary F1.
- Supervised candidates are selected by validation macro F1. Logistic Regression wins ties within 0.01. The final test was evaluated after selection. Application validation macro F1 was 0.895 for Logistic Regression and 0.869 for Random Forest. Network validation macro F1 was 0.488 and 0.486 respectively.

All table metrics use anomaly as the positive class. The persisted reports include binary and applicable multiclass matrices, per-class metrics, feature schema and hashes, model parameters, validation scores, split details and UTC timestamps. The latency fields are single-event wall-clock measurements over 120 rows on the local host, including fitted preprocessing and model prediction after feature extraction. Sigma timing includes its matcher. Latency varies with host load.

| Dataset | Detector | Accuracy | Precision | Recall | F1 | FPR | Median / P95 ms | Matrix TN / FP / FN / TP |
|---|---|---:|---:|---:|---:|---:|---:|---|
| Application | Logistic Regression | .649 | .657 | .778 | .712 | .512 | 11.89 / 22.15 | 237 / 249 / 136 / 476 |
| Application | Random Forest | .607 | .610 | .817 | .698 | .658 | 26.72 / 46.56 | 166 / 320 / 112 / 500 |
| Application | Isolation Forest | .609 | .623 | .755 | .683 | .574 | 13.82 / 30.53 | 207 / 279 / 150 / 462 |
| Application | Sigma | .682 | .783 | .595 | .676 | .208 | 0.09 / 0.29 | 385 / 101 / 248 / 364 |
| Public network | Logistic Regression | .519 | .000 | .000 | .000 | .000 | 17.16 / 31.14 | 1,048 / 0 / 973 / 0 |
| Public network | Random Forest | .527 | 1.000 | .018 | .036 | .000 | 26.01 / 40.73 | 1,048 / 0 / 955 / 18 |
| Public network | Isolation Forest | .063 | .099 | .117 | .107 | .988 | 12.92 / 30.50 | 13 / 1,035 / 859 / 114 |

The application model's higher recall comes with approximately one false positive in every two held-out normal controls. This makes the application result suitable for observing disagreements in the lab. The selected network classifier missed all test anomalies. The capture-day and attack-family shift is substantial and deduplication materially reduces the small retained training class for some attacks. The benchmark gives no evidence for deploying the network model. Neither result estimates real-world performance. Most live business events omit aggregate counts, and displayed classifier probabilities are uncalibrated. Live and synthetic shadow observations are distinguishable by the optional simulation run ID. Shadow scoring has best-effort persistence and does not replay older events or retry after an observation write failure.

## Startup and reproduction

Start the Docker lab, SOC, and both Node demo applications before training. [Simulation lab startup](simulation-lab.md) · [Field Supply](../monitored-store/README.md) · [Employee Management Portal](../employee-portal/README.md)

Run the following PowerShell commands from `aegis-ai`. Artifacts are local research output under `services/detection-engine/ml-artifacts`, ignored by Git. The Docker service mounts that directory through its existing service mount.

```powershell
$env:AEGIS_SIMULATION_LAB = '1'
$env:AEGIS_ML_SHADOW = 'true'
$lab = @('-p', 'aegis-pipeline-test', '-f', 'infrastructure/docker/docker-compose.yml', '-f', 'infrastructure/docker/compose.pipeline-test.yml')

# External access is required only to reproduce the official public CSV sample.
docker compose @lab exec -T detection-engine python -m app.offline_ml.public_data ml-artifacts/public-input

# Optional. Copy the JSONL-format Milestone 4 snapshot into this directory first.
docker compose @lab exec -T detection-engine python -m app.offline_ml.train --public-input ml-artifacts/public-input --live-export ml-artifacts/live-companion.zip

# Recreate only the detector, keeping its existing lab volumes and services.
docker compose @lab up -d --no-deps --force-recreate detection-engine
```

Omit `--live-export` when no companion snapshot is available. Omit `--public-input` to train only application models, or pass `--only-public --public-input ml-artifacts/public-input` to train only the public benchmark. The default artifact directory is `ml-artifacts`. `APPLICATION_ML_ARTIFACT_DIR` and `--output` can point the API and trainer to the same local directory. `APPLICATION_ML_SHADOW_ENABLED` defaults to false and is set by `AEGIS_ML_SHADOW` in the isolated Compose overlay. Restart the detector after retraining to load the selected model. The loader checks the feature schema, scikit-learn version, filename and checksum. Joblib can execute Python while loading, so supply only artifacts created by this trainer under trusted local control.

| Service | Local URL |
|---|---|
| Central SOC · ML Evaluation | http://127.0.0.1:13000/ml |
| Field Supply | http://127.0.0.1:13010 |
| Employee Management Portal | http://127.0.0.1:13020 |
| Telemetry Collector | http://127.0.0.1:18002 |
| Detection Engine · ML API | http://127.0.0.1:18004/api/v1/ml/evaluation |
| Response Orchestrator | http://127.0.0.1:18005 |

Run the offline and regression tests and smoke tests with the lab running:

```powershell
docker compose @lab exec -T detection-engine python -m pytest -q
docker compose @lab exec -T agent-orchestrator python -m pytest -q
docker compose @lab exec -T telemetry-collector python -m unittest discover -s tests/unit -p test_application_events.py
$collectorSource = (Resolve-Path services/telemetry-collector).Path
docker run --rm --network none --mount "type=bind,source=$collectorSource,target=/app,readonly" aegis-pipeline-test-detection-engine python -m pytest -q -p no:cacheprovider tests/unit/test_normalizer.py
npm.cmd --prefix monitored-store test
npm.cmd --prefix employee-portal test
npm.cmd --prefix frontend run type-check -- --incremental false

node scripts/smoke-multi-application.mjs
node scripts/smoke-monitored-store.mjs
node scripts/smoke-simulation.mjs
$env:AEGIS_SMOKE_DASHBOARD = '1'
node scripts/smoke-pipeline.mjs
# --browser uses installed Chrome. Set CHROME_PATH for other installations.
node scripts/smoke-ml.mjs --browser
```

The smoke fixtures use project-owned services and fictional accounts. Run the multi-application smoke before the storefront smoke. If rerunning it after recent storefront alerts, allow a detector sweep of up to 60 seconds to clear the closed in-memory correlation bucket. The ML smoke expects the recorded default model. The public CSV download is the only external network data access. The existing approval workflow stays in place, with reviewer authentication and production authorization remaining outside this milestone.

## Persisted research artifacts

- `application-evaluation.json` and `public-network-evaluation.json` hold the measured reports.
- `application-v1-42-04e8d51dc4f1-isolation_forest.joblib`, `application-v1-42-04e8d51dc4f1-logistic_regression.joblib`, and `application-v1-42-04e8d51dc4f1-random_forest.joblib` contain the application models and fitted preprocessing.
- `public-network-v1-42-a800a7c1c8b0-isolation_forest.joblib`, `public-network-v1-42-a800a7c1c8b0-logistic_regression.joblib`, and `public-network-v1-42-a800a7c1c8b0-random_forest.joblib` contain the public network models and fitted preprocessing.
- `application-data/04e8d51dc4f1/` holds `train-features.jsonl`, `train-labels.jsonl`, `validation-features.jsonl`, `validation-labels.jsonl`, `test-features.jsonl`, and `test-labels.jsonl`.
- `public-input/` holds `train.csv`, `validation.csv`, `test.csv`, and `source.json`. `live-companion.zip` is the local copy of the existing snapshot.
