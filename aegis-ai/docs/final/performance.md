# Project Aegis laboratory performance

The saved deterministic evaluation ran three anomalous scenarios per application across Field Supply and Employee Portal. It produced six incidents and 24 timed events. A reviewer approved each simulated response. The source records retain run IDs and timestamp evidence. [Saved measurements](performance-fallback.json)

| Measurement | Timestamp boundary | Samples | Mean (ms) | p95 (ms) |
| --- | --- | ---: | ---: | ---: |
| Ingestion | Source event time to collector ingestion | 24 | 854.75 | 3164.00 |
| Collector to detector | Collector ingestion to detection start | 24 | 492.71 | 1109.00 |
| Detection processing | Detector duration per event | 24 | 23.55 | 130.23 |
| Time to detect | Source timestamp to detection completion for the first completed alerting event in each run | 6 | 1240.17 | 3465.00 |
| Investigation | First agent start to last agent finish | 6 | 2028.00 | 3394.00 |
| Knowledge retrieval | Recorded duration of the knowledge stage | 6 | 525.17 | 1207.00 |
| Response proposal | First agent start to proposal audit entry | 6 | 2215.50 | 3661.00 |
| Approval to simulated execution | Approval audit entry to simulated execution audit entry | 6 | 43.17 | 85.00 |
| End to end | Scenario creation to simulated execution, including approval | 6 | 8103.50 | 13409.00 |
| Simulator completion | Scenario creation to simulator completion | 6 | 2587.17 | 4823.00 |

The saved run verified a catalog event from Field Supply and a profile event from Employee Portal. Each normal control produced four processed events, zero alerts, and zero incidents.

The evaluator uses the nearest-rank p95. With six samples that percentile is the largest observed value. Approval-to-execution time begins after the review decision. End-to-end timing includes the scripted review step. Model latency is unavailable for this deterministic run, which recorded zero model calls. These measurements apply to the local lab and its predefined scenarios.

| Agent | Samples | Mean (ms) | p95 (ms) |
|---|---:|---:|---:|
| Monitoring | 6 | 112.50 | 428 |
| Log processing | 6 | 232.17 | 394 |
| Threat detection evidence | 6 | 32.33 | 61 |
| Investigation timeline | 6 | 0.00 | 0 |
| Knowledge retrieval | 6 | 525.17 | 1207 |
| Deterministic explanation | 6 | 0.17 | 1 |
| Response recommendation | 6 | 6.33 | 35 |
| Reporting | 6 | 0.00 | 0 |

Agent durations are recorded in rounded whole milliseconds. A zero means below the reporting resolution. Detector processing uses its monotonic timer around the pipeline call, excluding acknowledgment, queuing, shadow scoring and publication. Time to detect uses the recorded end of processing for the earliest completed source event that produced an alert in each run. This report does not use a production MTTR measure.

## Live Ollama result

Ollama 0.6.8 and the **Qwen2.5 1.5B Instruct Q2_K** model installed successfully in a separate CPU-only Docker container. Before installation the host had **7.73 GiB total RAM**, **0.75–0.82 GiB free RAM** and at least **67 GiB free disk space** on the measured volumes. The Linux VM had about **3.69 GiB** total and **1.16 GiB** available before the model load. Ollama reported an approximately **1.0 GB** CPU working set for the loaded model. Its container was capped at 1,152 MiB, two CPUs and one request at a time.

The runner did not return a valid inference result before the **60-second** and **180-second** cold-load deadlines. During the attempts, Kafka reported unhealthy and a detector test reported an allocation error. These are observations under simultaneous load. No valid live inference latency or live incident explanation was collected. The model container was stopped, the downloaded model volume was preserved, and the presentation profile uses the deterministic path. [Optional Ollama setup](startup.md)

[Evaluation script](../../scripts/evaluate-lab.mjs) · [ML evaluation](ml-results.md) · [Panel demo](college-demo.md)
