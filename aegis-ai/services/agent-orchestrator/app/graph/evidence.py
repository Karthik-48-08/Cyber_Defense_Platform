"""Read-only investigation inputs from committed local detection and telemetry."""
import asyncio
from datetime import datetime, timezone

import httpx
import re
from uuid import UUID

from app.graph.knowledge import CONCEPTS

OPERATIONS = {
    "login": "authentication", "logout": "authentication", "register": "authentication",
    "catalog_view": "catalog", "cart_update": "cart", "order_place": "order",
    "profile_view": "profile", "directory_view": "directory", "leave_list": "leave",
    "leave_request": "leave", "leave_review": "authorization", "leave_decide": "authorization",
    "restricted_resource_access": "authorization", "request_summary": "traffic", "read_summary": "data_access",
}
OUTCOMES = {"success", "invalid", "denied", "rate_limited", "conflict", "error"}
SEVERITIES = {"critical", "high", "medium", "low", "info"}
LEGACY_ML = "aegis-ml-isolation-forest"


def identifier(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def event_identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) else None


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else None
    except (TypeError, ValueError):
        return None


def allowed(value, choices):
    return value if isinstance(value, str) and value in choices else None


def clean_alert(raw, incident_id, targets):
    alert_id = identifier(raw.get("id"))
    asset = allowed(raw.get("asset_id"), targets)
    rule = identifier(raw.get("rule_id")) or allowed(raw.get("rule_id"), {LEGACY_ML})
    if not alert_id or not asset or not rule or raw.get("incident_id") != incident_id:
        return None
    return {"id": alert_id, "rule_id": rule, "asset_id": asset, "application_id": targets[asset],
            "severity": allowed(raw.get("severity"), SEVERITIES), "event_id": event_identifier(raw.get("source_event_id")),
            "timestamp": timestamp(raw.get("source_timestamp")), "origin": "legacy_ml" if rule == LEGACY_ML else "sigma"}


def clean_event(raw, targets, run_id, ids):
    asset = allowed(raw.get("asset_id"), targets)
    event_id = event_identifier(raw.get("event_id"))
    occurrence = identifier(raw.get("occurrence_id"))
    occurred = timestamp(raw.get("@timestamp"))
    operation = allowed(raw.get("operation"), OPERATIONS)
    outcome = allowed(raw.get("outcome"), OUTCOMES)
    simulated = identifier(raw.get("simulation_run_id"))
    if not all((asset, event_id, occurrence, occurred, operation, outcome)) or event_id not in ids:
        return None
    if raw.get("application_id") != targets[asset] or (run_id and simulated != run_id):
        return None
    if raw.get("event_type") != "application" or OPERATIONS[operation] != raw.get("category"):
        return None
    counts = raw.get("features")
    counters = {name: counts[name] for name in ("request_count", "record_count")
                if isinstance(counts, dict) and type(counts.get(name)) is int and 0 <= counts[name] <= 100000}
    return {"id": event_id, "occurrence_id": occurrence, "timestamp": occurred, "asset_id": asset,
            "application_id": targets[asset], "simulation_run_id": simulated, "category": OPERATIONS[operation],
            "operation": operation, "outcome": outcome, "features": counters}


def clean_shadow(raw, events):
    event_id = event_identifier(raw.get("event_id"))
    item = events.get(event_id)
    score = raw.get("anomaly_score")
    version = raw.get("model_version")
    if (not item or any(raw.get(key) != item[key] for key in ("application_id", "asset_id", "occurrence_id", "simulation_run_id"))
            or timestamp(raw.get("source_timestamp")) != item["timestamp"]):
        return None
    if type(score) not in (int, float) or not 0 <= score <= 1 or not isinstance(version, str):
        return None
    if not re.fullmatch(r"application-v[0-9]+-[-0-9]+-[a-f0-9]{12}", version):
        return None
    prediction = allowed(raw.get("prediction"), {"normal", "authentication_anomaly", "denied_access",
                                                   "abnormal_traffic", "suspicious_data_access"})
    if not prediction:
        return None
    return {"event_id": event_id, "model_version": version, "prediction": prediction, "anomaly_score": score,
            "origin": "application_ml_shadow"}


class EvidenceSource:
    def __init__(self, client, settings):
        self.client = client
        self.detection = settings.detection_engine_url.rstrip("/") + "/api/v1"
        self.search = settings.elasticsearch_url.rstrip("/")

    async def fetch(self, path, **kwargs):
        response = await self.client.get(self.detection + path, **kwargs)
        response.raise_for_status()
        return response.json()

    async def monitor(self, incident_id):
        incident = await self.fetch(f"/incidents/{incident_id}")
        if incident.get("id") != incident_id:
            raise ValueError("Incident identity mismatch")
        registry = await self.fetch("/monitored-applications")
        targets = {row["asset_id"]: row["application_id"] for row in registry
                   if row["asset_id"] in incident.get("affected_assets", [])}
        run_id = identifier((incident.get("extra_data") or {}).get("simulation_run_id"))
        techniques = [item for item in incident.get("mitre_techniques", [])
                      if isinstance(item, str) and re.fullmatch(r"T[0-9]{4}(?:\.[0-9]{3})?", item)]
        return {"incident_id": incident_id, "severity": allowed(incident.get("severity"), SEVERITIES),
                "targets": targets, "run_id": run_id, "techniques": techniques, "alert_count": incident.get("alert_count")}

    async def logs(self, monitor):
        incident_id, targets, run_id = (monitor[key] for key in ("incident_id", "targets", "run_id"))
        raw_alerts = await self.fetch("/alerts", params={"incident_id": incident_id, "limit": 100})
        alerts = [alert for raw in raw_alerts if (alert := clean_alert(raw, incident_id, targets))]
        ids = {alert["event_id"] for alert in alerts if alert["event_id"]}
        warnings = []
        if run_id:
            try:
                run = await self.fetch(f"/simulations/runs/{run_id}")
                if targets.get(run["asset_id"]) == run["application_id"] and run.get("id") == run_id:
                    ids.update(row["event_id"] for row in run["events"] if row.get("processed") and event_identifier(row.get("event_id")))
                    if run.get("status") != "completed":
                        warnings.append("Simulation context was still incomplete.")
                else:
                    warnings.append("Simulation context identity could not be verified.")
            except (KeyError, httpx.HTTPError):
                warnings.append("Simulation context unavailable.")
        if monitor.get("alert_count") != len(alerts):
            warnings.append("Some linked alerts could not be verified for the monitored assets.")
        if not ids:
            return {"alerts": alerts, "events": [], "warnings": warnings}
        query = {
            "size": len(ids), "_source": ["event_id", "occurrence_id", "@timestamp", "event_type",
                "asset_id", "application_id", "category", "operation", "outcome", "simulation_run_id", "features"],
            "query": {"bool": {"filter": [{"terms": {"event_id": sorted(ids)}}, {"terms": {"asset_id": list(targets)}}]}},
        }
        events = {}
        for attempt in range(2):
            try:
                response = await self.client.post(f"{self.search}/aegis-events-*/_search", json=query, timeout=10)
                response.raise_for_status()
                for hit in response.json()["hits"]["hits"]:
                    if event := clean_event(hit["_source"], targets, run_id, ids):
                        events[event["id"]] = event
                if ids.issubset(events):
                    break
            except (httpx.HTTPError, KeyError, ValueError):
                pass  # Keep verified records and surface any remaining gaps below.
            if attempt == 0:
                await asyncio.sleep(0.5)
        if ids.difference(events):
            warnings.append("Some linked or receipt-backed normalized events were unavailable.")
        return {"alerts": alerts, "events": sorted(events.values(), key=lambda item: (item["timestamp"], item["id"])),
                "warnings": warnings}

    async def shadow(self, events):
        indexed = {event["id"]: event for event in events}
        if not indexed:
            return []
        params = [("limit", "200"), *(("event_id", key) for key in list(indexed)[:100])]
        return [score for raw in await self.fetch("/ml/observations", params=params)
                if (score := clean_shadow(raw, indexed))]


def investigation_categories(events, alert_ids):
    return sorted({event["category"] for event in events if event["id"] in alert_ids and event["category"] in CONCEPTS})
