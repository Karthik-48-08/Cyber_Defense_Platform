"""
CopilotReasoningEngine — Ollama llama3.2 with simplified prompt for reliable JSON output.
"""
import json
import logging
import os
import re

import httpx

logger = logging.getLogger(__name__)

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2")
LLM_TIMEOUT = int(os.environ.get("LLM_TIMEOUT_SECONDS", "30"))

SYSTEM_PROMPT = """You are Aegis Copilot, a friendly and knowledgeable SOC analyst assistant.

Write your "answer" like you're briefing a colleague, not printing a log dump:
- Use plain, natural sentences — no raw pipe-delimited or bullet-dump formatting
- Summarize and prioritize: lead with what matters most (highest severity, most urgent), don't just list everything in order
- Group related items conversationally (e.g. "There are 2 high-severity alerts on asset-ws01 involving scheduled task creation and encoded PowerShell — worth a look first.")
- Keep it concise — a few sentences, not a wall of text
- "answer" must always be a single plain string, never a list or nested object

Always respond with ONLY a JSON object, no other text:
{"answer": "your response here", "action_proposal": null}

If you want to propose an action use:
{"answer": "your response", "action_proposal": {"action_type": "isolate_host", "target": "asset-id", "reasoning": "reason", "risk_level": "high"}}

Action types: block_ip, isolate_host, kill_process, collect_logs, notify_soc, force_password_reset, escalate_to_analyst, enrich_asset
Never execute actions yourself. Always respond with valid JSON only."""


class CopilotReasoningEngine:
    def __init__(self):
        self._http = httpx.AsyncClient(timeout=LLM_TIMEOUT)

    async def close(self):
        await self._http.aclose()

    async def generate_response(self, user_message, context, history):
        try:
            ctx = self._trim_context(context)
            alerts = ctx.get("recent_alerts", ctx.get("alerts", []))
            incidents = ctx.get("recent_incidents", [])

            prompt_parts = []
            if alerts:
                prompt_parts.append(f"Current alerts ({len(alerts)} shown):")
                for a in alerts[:5]:
                    prompt_parts.append(f"- {a.get('severity','?').upper()} | {a.get('mitre_technique','?')} | asset: {a.get('asset_id','?')} | rule: {a.get('rule_id','?')}")
            if incidents:
                prompt_parts.append(f"\nCurrent incidents ({len(incidents)} shown):")
                for i in incidents[:3]:
                    prompt_parts.append(f"- {i.get('severity','?').upper()} | {i.get('title','?')} | assets: {i.get('affected_assets',[])} | techniques: {i.get('mitre_techniques',[])}")
            threat_intel = ctx.get("threat_intel_matches", [])
            if threat_intel:
                prompt_parts.append("\nThreat intelligence lookups for indicators mentioned in the question:")
                for ti in threat_intel:
                    status = "MALICIOUS" if ti.get("is_malicious") else "not found in threat intel feeds"
                    prompt_parts.append(
                        f"- {ti.get('ioc_type','?').upper()} {ti.get('value','?')}: {status} "
                        f"({ti.get('match_count',0)} match(es))"
                    )
            if history:
                prompt_parts.append("\nPrevious messages:")
                for h in history[-4:]:
                    prompt_parts.append(f"{h['role']}: {h['content'][:100]}")

            prompt_parts.append(f"\nAnalyst: {user_message}")
            prompt_parts.append(
                '\nRespond conversationally in the "answer" field, as JSON: {"answer": "...", "action_proposal": null}'
            )
            prompt = "\n".join(prompt_parts)

            response = await self._http.post(
                f"{OLLAMA_BASE_URL}/api/generate",
                json={"model": OLLAMA_MODEL, "prompt": prompt, "system": SYSTEM_PROMPT, "stream": False, "format": "json"},
            )
            if response.status_code != 200:
                return self._heuristic_response(user_message, context)

            raw = response.json().get("response", "")
            parsed = self._parse_llm_output(raw)
            if parsed and parsed.get("answer"):
                answer = parsed["answer"]
                if isinstance(answer, list):
                    answer = " ".join(str(a) for a in answer)
                elif not isinstance(answer, str):
                    answer = str(answer)
                return answer.strip(), parsed.get("action_proposal"), True
            return self._heuristic_response(user_message, context)

        except Exception as e:
            logger.warning(f"Ollama error: {e}")
            return self._heuristic_response(user_message, context)

    def _trim_context(self, context):
        trimmed = dict(context)
        for key in ("recent_alerts", "related_alerts", "alerts", "mentioned_asset_alerts"):
            if key in trimmed and isinstance(trimmed[key], list):
                trimmed[key] = trimmed[key][:5]
        return trimmed

    def _parse_llm_output(self, raw):
        try:
            cleaned = re.sub(r"^```json\s*|\s*```$", "", raw.strip()).strip()
            return json.loads(cleaned)
        except Exception:
            return None

    def _heuristic_response(self, user_message, context):
        msg_lower = user_message.lower()
        ctx_type = context.get("type", "general")
        if ctx_type == "incident":
            return self._heuristic_incident(context)
        if ctx_type == "alert":
            return self._heuristic_alert(context)
        if ctx_type == "asset":
            return self._heuristic_asset(context)
        threat_intel = context.get("threat_intel_matches", [])
        if threat_intel:
            return self._heuristic_threat_intel(threat_intel), None, False
        open_alerts = context.get("open_alerts_count", 0)
        open_incidents = context.get("open_incidents_count", 0)
        predictions = context.get("active_predictions", [])
        if "predict" in msg_lower or "threat" in msg_lower:
            if predictions:
                top = predictions[0]
                return f"Active prediction: '{top.get('threat_type','unknown')}' with confidence {top.get('confidence',0):.2f}. {len(predictions)} total predictions.", None, False
            return "No active threat predictions.", None, False
        return f"I can see {open_alerts} open alert(s) and {open_incidents} open incident(s). Ask me about a specific incident, alert, or asset.", None, False

    def _heuristic_incident(self, context):
        inc = context.get("incident")
        if not inc:
            return f"Incident {context.get('id')} not found.", None, False
        techniques = inc.get("mitre_techniques", [])
        answer = f"Incident '{inc.get('title','?')}' — {inc.get('severity','?')} severity, {inc.get('alert_count',0)} alerts across {len(inc.get('affected_assets',[]))} asset(s). Techniques: {', '.join(techniques) or 'N/A'}."
        proposal = None
        if "T1021" in techniques or "T1078" in techniques:
            asset = (inc.get("affected_assets") or [None])[0]
            if asset:
                proposal = {"action_type": "isolate_host", "target": asset, "reasoning": "Lateral movement detected.", "risk_level": "high"}
        return answer, proposal, False

    def _heuristic_alert(self, context):
        alert = context.get("alert")
        if not alert:
            return f"Alert {context.get('id')} not found.", None, False
        answer = f"Alert '{alert.get('rule_id','?')}' on {alert.get('asset_id','?')} — {alert.get('severity','?')} severity, confidence {alert.get('confidence_score',0):.2f}, technique {alert.get('mitre_technique','N/A')}."
        proposal = None
        if alert.get("confidence_score", 0) >= 0.7 and str(alert.get("mitre_technique","")).startswith("T1110"):
            proposal = {"action_type": "force_password_reset", "target": alert.get("asset_id","?"), "reasoning": "High-confidence brute force.", "risk_level": "medium"}
        return answer, proposal, False

    def _heuristic_asset(self, context):
        alerts = context.get("alerts", [])
        asset_id = context.get("id")
        answer = f"Asset {asset_id} has {len(alerts)} alert(s)."
        if any(a.get("severity") in ("critical","high") for a in alerts):
            answer += " High/critical severity alerts present — recommend review."
        return answer, None, False
    def _heuristic_threat_intel(self, threat_intel):
        lines = []
        for ti in threat_intel:
            label = f"{ti.get('ioc_type','?').upper()} {ti.get('value','?')}"
            if ti.get("is_malicious"):
                sources = {m.get("source") for m in ti.get("matches", []) if m.get("source")}
                lines.append(
                    f"⚠ {label} is a KNOWN MALICIOUS indicator "
                    f"({ti.get('match_count',0)} match(es), source(s): {', '.join(sources) or 'unknown'})."
                )
            else:
                lines.append(f"{label} has no matches in our threat intel feeds — not flagged as malicious.")
        return " ".join(lines)
