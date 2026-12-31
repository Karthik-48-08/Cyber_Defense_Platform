"""
Aegis AI — Agent Orchestrator LangGraph State Machine

Nodes (in order):
  triage_node   → calls Ollama, falls back to heuristics on any error
  playbook_node → selects playbook, instantiates ActionSteps
  approval_node → routes: automated → execute_node | supervised/manual → END
  execute_node  → runs steps sequentially, collects results
  report_node   → builds final report, syncs incident/alert status back to
                  Detection Engine so the UI reflects that the response ran

The graph compiles and runs WITHOUT a live Ollama, Kafka, or PostgreSQL.
All external I/O is injected via the state dict so unit tests can mock it.
The Detection Engine sync call is best-effort and never raises — a failed
sync should not break the orchestrator pipeline itself.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional, TypedDict

import httpx
from langgraph.graph import END, StateGraph

from app.agents.executor import ActionExecutor
from app.agents.playbooks import ActionStep, PlaybookEngine
from app.agents.triage import IncidentTriageAgent

logger = logging.getLogger(__name__)

DETECTION_ENGINE_URL = os.environ.get("DETECTION_ENGINE_URL", "http://localhost:8004")
AUTOMATED_ACTIONS = frozenset({"collect_logs", "notify_soc", "escalate_to_analyst", "enrich_asset"})


# ── State ────────────────────────────────────────────────────────────────────

class OrchestratorState(TypedDict, total=False):
    incident: dict[str, Any]
    triage: dict[str, Any]
    selected_playbook: str
    playbook_steps: list[dict[str, Any]]
    task_id: str
    actions_results: list[dict[str, Any]]
    final_report: dict[str, Any]
    error: Optional[str]
    approved_by: str
    simulation_only: bool


# ── Node implementations ─────────────────────────────────────────────────────

async def triage_node(state: OrchestratorState) -> OrchestratorState:
    """Call IncidentTriageAgent — always succeeds (heuristic fallback on any error)."""
    incident = state.get("incident") or {}
    try:
        agent = IncidentTriageAgent()
        result = await agent.triage(incident)
        triage = result.model_dump()
    except Exception as exc:
        # Belt-and-suspenders: triage() already never raises, but guard anyway
        logger.error("Unexpected error in triage_node: %s", exc)
        triage = {
            "urgency_score": 0.55,
            "attack_stage": "execution",
            "recommended_response_tier": "supervised",
            "summary": f"Triage failed unexpectedly: {exc}",
            "key_indicators": ["triage_node_fallback"],
        }

    return {**state, "triage": triage}


async def playbook_node(state: OrchestratorState) -> OrchestratorState:
    """Select playbook and instantiate steps."""
    incident = state.get("incident") or {}
    triage = state.get("triage") or {}

    engine = PlaybookEngine()
    mitre_techniques: list[str] = incident.get("mitre_techniques") or []
    attack_stage: str = triage.get("attack_stage", "execution")
    severity: str = incident.get("severity", "medium")

    try:
        playbook = engine.select_playbook(mitre_techniques, attack_stage, severity)
        steps = engine.instantiate_steps(playbook, incident)

        return {
            **state,
            "selected_playbook": playbook.name,
            "playbook_steps": [s.to_dict() for s in steps],
        }
    except Exception as exc:
        logger.error("playbook_node error: %s", exc)
        return {
            **state,
            "selected_playbook": "generic_investigation",
            "playbook_steps": [
                ActionStep("collect_logs").to_dict(),
                ActionStep("escalate_to_analyst").to_dict(),
            ],
            "error": str(exc),
        }


async def approval_node(state: OrchestratorState) -> OrchestratorState:
    """
    Routing node — does NOT execute anything.
    Automated incidents pass through; supervised/manual stop here (pending approval).
    The actual routing decision is in _route_after_approval().
    """
    return state  # state is passed unchanged; routing logic is in the conditional edge


def can_execute_automatically(state: OrchestratorState) -> bool:
    triage = state.get("triage") or {}
    tier = triage.get("recommended_response_tier", "supervised")
    return tier == "automated" and all(
        step.get("action_type") in AUTOMATED_ACTIONS
        for step in state.get("playbook_steps", [])
    )


def _route_after_approval(state: OrchestratorState) -> str:
    return "execute_node" if can_execute_automatically(state) else END


async def execute_node(state: OrchestratorState) -> OrchestratorState:
    """Run playbook steps sequentially and collect results."""
    incident = state.get("incident") or {}
    raw_steps = state.get("playbook_steps") or []
    if not state.get("approved_by") and any(
        step.get("action_type") not in AUTOMATED_ACTIONS for step in raw_steps
    ):
        raise PermissionError("Consequential response actions require approval")

    executor = ActionExecutor(simulation_only=True) if state.get("simulation_only") else ActionExecutor()
    results: list[dict[str, Any]] = []

    for step_dict in raw_steps:
        step = ActionStep(
            action_type=step_dict.get("action_type", "unknown"),
            target=step_dict.get("target", ""),
            parameters=step_dict.get("parameters", {}),
        )
        result = await executor.execute(step, incident)
        results.append(result)
        logger.info(
            "Action %s → %s (%dms)",
            result["action_type"],
            result["status"],
            result["duration_ms"],
        )

    return {**state, "actions_results": results}


# ── Detection Engine sync (best-effort, never raises) ────────────────────────

async def _sync_incident_status(
    incident_id: Optional[str], status: str
) -> dict[str, Any]:
    """PATCH the incident's status on Detection Engine. Returns a small status
    dict for inclusion in the final report — never raises on failure."""
    if not incident_id:
        return {"attempted": False, "reason": "no incident_id"}

    url = f"{DETECTION_ENGINE_URL}/api/v1/incidents/{incident_id}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.patch(url, json={"status": status})
            if resp.status_code == 200:
                logger.info("Incident %s status synced to '%s'", incident_id, status)
                return {"attempted": True, "success": True, "status": status}
            logger.warning(
                "Incident sync got HTTP %s for %s", resp.status_code, incident_id
            )
            return {
                "attempted": True,
                "success": False,
                "http_status": resp.status_code,
            }
    except Exception as exc:
        logger.warning("Incident sync failed for %s: %s", incident_id, exc)
        return {"attempted": True, "success": False, "error": str(exc)}


async def _sync_alert_statuses(
    alert_ids: list[str], status: str
) -> dict[str, Any]:
    """PATCH each related alert's status on Detection Engine. Best-effort —
    individual failures are recorded but don't stop the loop or raise."""
    if not alert_ids:
        return {"attempted": False, "reason": "no alert_ids"}

    succeeded = 0
    failed = 0
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            for alert_id in alert_ids:
                url = f"{DETECTION_ENGINE_URL}/api/v1/alerts/{alert_id}"
                try:
                    resp = await client.patch(url, json={"status": status})
                    if resp.status_code == 200:
                        succeeded += 1
                    else:
                        failed += 1
                        logger.warning(
                            "Alert sync got HTTP %s for %s", resp.status_code, alert_id
                        )
                except Exception as exc:
                    failed += 1
                    logger.warning("Alert sync failed for %s: %s", alert_id, exc)
    except Exception as exc:
        logger.warning("Alert sync client error: %s", exc)

    return {"attempted": True, "succeeded": succeeded, "failed": failed}


def _resolve_incident_id(incident: dict[str, Any]) -> Optional[str]:
    return incident.get("incident_id") or incident.get("id")


def _resolve_alert_ids(incident: dict[str, Any]) -> list[str]:
    """Best-effort extraction of related alert IDs from whatever shape the
    incident dict happens to carry — different callers populate this
    differently, so we check a few plausible field names."""
    for field in ("alert_ids", "alerts", "related_alert_ids"):
        val = incident.get(field)
        if isinstance(val, list) and val:
            # Handle both plain ID lists and lists of alert dicts
            if isinstance(val[0], dict):
                return [a.get("alert_id") or a.get("id") for a in val if a.get("alert_id") or a.get("id")]
            return [str(v) for v in val]
    return []


async def report_node(state: OrchestratorState) -> OrchestratorState:
    """Build final report, then sync the incident (and alerts, if known) back
    to Detection Engine so the Alerts/Incidents pages reflect that a response
    actually ran instead of staying OPEN forever."""
    incident = state.get("incident") or {}
    triage = state.get("triage") or {}
    results = state.get("actions_results") or []

    success_count = sum(1 for r in results if r.get("status") == "success")
    failed_count = sum(1 for r in results if r.get("status") == "failed")

    # Decide the outcome status for the incident/alerts.
    # - All actions succeeded (and at least one ran) → resolved
    # - Some succeeded, some failed → contained (partial response)
    # - Nothing ran or nothing succeeded → leave as-is, no sync
    sync_result: dict[str, Any] = {"incident": {"attempted": False}, "alerts": {"attempted": False}}
    if results:
        if success_count > 0 and failed_count == 0:
            new_status = "resolved"
        elif success_count > 0:
            new_status = "contained"
        else:
            new_status = None

        if new_status:
            incident_id = _resolve_incident_id(incident)
            alert_ids = _resolve_alert_ids(incident)

            sync_result["incident"] = await _sync_incident_status(incident_id, new_status)
            alert_target_status = "closed" if new_status == "resolved" else "in_progress"
            sync_result["alerts"] = await _sync_alert_statuses(alert_ids, alert_target_status)

    final_report = {
        "incident_id": incident.get("id") or incident.get("incident_id"),
        "incident_title": incident.get("title") or incident.get("incident_title"),
        "severity": incident.get("severity"),
        "triage_summary": triage.get("summary"),
        "urgency_score": triage.get("urgency_score"),
        "attack_stage": triage.get("attack_stage"),
        "playbook": state.get("selected_playbook"),
        "total_actions": len(results),
        "successful_actions": success_count,
        "failed_actions": failed_count,
        "actions": results,
        "completed_at": datetime.now(tz=timezone.utc).isoformat(),
        "error": state.get("error"),
        "detection_engine_sync": sync_result,
    }

    return {**state, "final_report": final_report}


# ── Build the graph ──────────────────────────────────────────────────────────

def build_graph() -> StateGraph:
    graph = StateGraph(OrchestratorState)

    graph.add_node("triage_node", triage_node)
    graph.add_node("playbook_node", playbook_node)
    graph.add_node("approval_node", approval_node)
    graph.add_node("execute_node", execute_node)
    graph.add_node("report_node", report_node)

    graph.set_entry_point("triage_node")

    graph.add_edge("triage_node", "playbook_node")
    graph.add_edge("playbook_node", "approval_node")
    graph.add_conditional_edges(
        "approval_node",
        _route_after_approval,
        {"execute_node": "execute_node", END: END},
    )
    graph.add_edge("execute_node", "report_node")
    graph.add_edge("report_node", END)

    return graph


# Compile once at module level — this must succeed without any live services
compiled_graph = build_graph().compile()


async def run_pipeline(incident: dict[str, Any], task_id: str = "") -> OrchestratorState:
    """
    Entry point for the full agent pipeline.
    Returns the final state regardless of LLM / Kafka availability.
    """
    initial_state: OrchestratorState = {
        "incident": incident,
        "triage": {},
        "selected_playbook": "",
        "playbook_steps": [],
        "task_id": task_id,
        "actions_results": [],
        "final_report": {},
        "error": None,
    }

    final_state = await compiled_graph.ainvoke(initial_state)
    return final_state
