# Project Aegis · Windows startup and recovery

## Prerequisites

Use Windows PowerShell, Docker Desktop with its Linux engine, and Node 22.13 or newer with npm. Check that ports 13000, 13010, 13020, 18000, 18002, 18004 and 18005 are free or already occupied by this lab. Install the project's frontend dependencies and build project service images once. Allow startup time for Kafka, Elasticsearch and the Kafka topic initializer. Existing SQLite data and Docker volumes are reused.

From the `aegis-ai` directory:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/lab.ps1 -Action Start -Build -InstallFrontend
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/lab.ps1 -Action Health
```

Omit `-Build -InstallFrontend` when images and dependencies are already installed. The startup script creates private fictional account configuration only when that file does not exist. It verifies dependency health, provisions the fictional analyst and reviewer, and then starts missing host processes. A working listener from this lab is reused. The bootstrap administrator is rotated through Gateway on first provisioning. Keep `.lab-auth/lab.env` and the Employee Portal's `.data` directory private. They are excluded from the submission archive.

The packaged application and public-network report files and trained Joblib bundles populate the ML dashboard and application shadow model. The existing active model remains advisory. For an installation without those artifacts, follow the training commands in the [ML evaluation runbook](../../scripts/ml-evaluation.md). The isolated Gateway requires the generated JWT settings file. Preserve that file across restarts if the existing database should continue to use the same fictional credentials.

| Surface | Loopback address |
|---|---|
| Central SOC | http://127.0.0.1:13000 |
| Field Supply | http://127.0.0.1:13010 |
| Employee Management Portal | http://127.0.0.1:13020 |
| Gateway | http://127.0.0.1:18000 |
| Telemetry collector | http://127.0.0.1:18002 |
| Detection Engine | http://127.0.0.1:18004 |
| Agent Orchestrator | http://127.0.0.1:18005 |
| Optional Ollama | http://127.0.0.1:11434 |

## Optional local Ollama

Use the default deterministic mode when memory is tight. If local model download has been approved, install the CPU-only Ollama service after the core lab is running. It uses the lab project network, a loopback-published API, one concurrent request, and a named model volume.

```powershell
docker pull ollama/ollama:0.6.8
docker run -d --name aegis-lab-ollama --network aegis-pipeline-test_aegis-network --memory 1152m --memory-swap 1152m --cpus 2 -e OLLAMA_CONTEXT_LENGTH=1024 -e OLLAMA_NUM_PARALLEL=1 -e OLLAMA_MAX_LOADED_MODELS=1 -e OLLAMA_KEEP_ALIVE=0 -p 127.0.0.1:11434:11434 --mount type=volume,source=aegis-lab-ollama-models,target=/root/.ollama ollama/ollama:0.6.8
docker exec aegis-lab-ollama ollama pull qwen2.5:1.5b-instruct-q2_K
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/lab.ps1 -Action Start -LiveModel
```

For an existing Ollama container use `docker start aegis-lab-ollama`. The quantized Qwen tag is 1.54B parameters and approximately 676 MB on disk. Inference uses more RAM than the weights alone. The orchestrator uses a 1,024-token context, at most 48 output tokens, two CPU threads and zero temperature. It keeps the runner warm for up to two minutes between requests. Start the local model rehearsal before presenting, and avoid running the entire regression suite while loading it. The validator permits only indices for existing evidence and references. [Official Ollama Docker instructions](https://docs.ollama.com/docker) · [Approved model tag](https://ollama.com/library/qwen2.5%3A1.5b-instruct-q2_K)

If startup or inference fails, rerun Start without `-LiveModel`. In that configuration a fresh report identifies the deterministic explanation. Stop the standalone model container with `docker stop aegis-lab-ollama` to release RAM while preserving its model volume.

## Stop and recover

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/lab.ps1 -Action Stop
```

The Stop action shuts down only host processes started and recorded by the script and the named isolated Compose project. It neither removes volumes nor stops the separate Ollama container. If a host application was started in another terminal, stop it from that terminal after finishing the demo. Do not run `down -v` or remove the local data directories.

For startup errors, check Docker Desktop and `docker compose --env-file .lab-auth/lab.env -p aegis-pipeline-test -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/compose.pipeline-test.yml ps`. A stale ZooKeeper broker registration can take a session timeout to expire after abrupt host shutdown. Wait for ZooKeeper to report healthy, then restart only the Kafka service if needed. The isolated topic initializer lists existing topics first and creates only missing topics. Reusing the same project name retains data. If an HTTP port is already owned by another process, identify it before changing or stopping anything.

On Windows the Docker bind-mounted topic script uses LF endings. Keep its existing line endings when editing it.

A browser with a cold Next.js route can take time to compile its first load. Open the presentation tabs in advance and run smoke scripts sequentially. The multi-application regression uses simulation-run-specific correlation so it can be repeated without waiting for an earlier live incident bucket to clear.

## Reproduce the final evidence and submission

```powershell
node scripts/evaluate-lab.mjs
node scripts/verify-final-browser.mjs
node scripts/package-submission.mjs
```

The evaluator runs three anomalous scenarios per application, verifies both normal controls and records six authorized simulations. It refreshes the final benchmark JSON, synthetic-only dataset and sanitized reports. Use it in the isolated lab with both fictional application stores configured. The packaging script creates `.lab-runtime/aegis-submission.zip` from a source allowlist, verifies the archive manifest and checks included files for the local lab's generated secrets. The ZIP omits raw live data, SQLite stores, private account files and the separately installed Ollama model.
