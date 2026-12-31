# Project Aegis · 12-minute college panel demonstration

## Before the panel

Start the lab with [the Windows guide](startup.md) and run the health check. Open the SOC, both business apps, the Simulation Engine, Agent Activity, Response Center, and ML Evaluation once to warm the frontend. Sign in to the Employee Portal with a fictional employee and prepare a reviewer session separately in the SOC. Use the local configuration to retrieve passwords out of view. Leave password values, developer tools, and auth files off the projector.

| Time | Action | Expected observable result |
|---:|---|---|
| 0:00–1:00 | Open the [SOC Overview](http://127.0.0.1:13000). Explain the collector, Kafka, Elasticsearch and the two app identities. | Service health and application availability come from the running lab. |
| 1:00–2:30 | Open [Field Supply](http://127.0.0.1:13010) and browse products. Open the [Employee Portal](http://127.0.0.1:13020), sign in as a fictional employee and open their profile. Open [Security Logs](http://127.0.0.1:13000/logs) for each app. | Catalog and profile events are shown as application activity with real timestamps and stable event IDs. |
| 2:30–4:00 | In the [Simulation Engine](http://127.0.0.1:13000/simulator) run **Authentication anomaly** for Field Supply and **Suspicious data access** for the Employee Portal. Run **Normal activity** as a control for each. | Each anomaly fixture yields four processed events, two alerts and one incident. Each normal control yields four processed events and zero alerts or incidents. |
| 4:00–5:00 | Open the synthetic run's security logs and alerts. Point to one exact event ID and compare the Sigma match with the advisory ML score. | The simulation marker scopes logs and alerts. The model contributes evidence while Sigma and correlation control the incident. |
| 5:00–7:30 | Open [Agent Activity](http://127.0.0.1:13000/agent-activity) and the incident report. Explain Monitoring, Log Processing, Detection and Investigation briefly. Then open Knowledge, Explanation, Response and Reporting. | The eight persisted stages show real durations and outputs. Authentication retrieves `auth-review-v1`; data access retrieves `data-review-v1`. Timeline rows link to original event IDs, and the explanation distinguishes a measured outcome from an unverified compromise claim. |
| 7:30–9:00 | In the [Response Center](http://127.0.0.1:13000/tasks), open each incident-scoped proposal and choose **Approve and simulate** as the reviewer. | The approval audit names the authenticated reviewer. Exactly one simulation completes for each proposal; the outcome and action log are marked simulated. |
| 9:00–10:00 | Open [Reports](http://127.0.0.1:13000/reports) and choose **Export JSON**. | The report contains linked events, alerts, knowledge IDs, evidence-bound explanation and the simulated response outcome. A verified example is included in the submission bundle. |
| 10:00–12:00 | Open [ML Evaluation](http://127.0.0.1:13000/ml) and show the [latency summary](performance.md). | Explain the 71.2% application baseline F1 and 51.2% false-positive rate, the failed refinement promotion, and the public model's missed anomalies. Present measured times and their sample counts. |

For the AI segment, show the **Deterministic explanation** mode label on this laptop. Explain how LangGraph and retrieval produce a sourced timeline and a reviewable proposal. Ollama and the requested quantized model are installed, but the timed cold loads did not complete on this machine. Use live mode in a rehearsal only after confirming adequate resources and a successful local inference. A live model can prioritize an existing verified signal and citation through a structured response.

## Recovery options

- If a presentation page is slow, let its first frontend compile finish and reopen the incident from Agent Activity or Reports. Avoid launching another anomaly scenario while waiting.
- If Ollama times out, keep the same incident report and show its recorded fallback. Restarting the orchestrator in deterministic mode preserves earlier investigations and approvals.
- If a scenario is partial, open its status and verify Collector, Kafka, and Detection Engine health. Start one new predefined run after recovery. The package includes sanitized records from completed runs so the panel can still inspect evidence and the simulated audit.
- If approval is unavailable, check the reviewer account and Gateway health. The failed authorization stays visible and blocks execution. Use the exported completed report to explain the expected audit stages.
- If time is limited, run one application's scenario live, then show the second application's independently recorded result and both normal controls.
