"""
ContextRetriever — fetches relevant structured data from downstream Aegis services
so the copilot can reason about current SOC state. No vector search needed: the
data is small and structured enough to fetch directly and filter/truncate.
"""
import logging
import re

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class ContextRetriever:
    def __init__(self):
        self._http = httpx.AsyncClient(timeout=8.0)

    async def close(self):
        await self._http.aclose()

    # ─── Specific context (when chat opened from an incident/alert/asset page) ──

    async def get_incident_context(self, incident_id: str) -> dict:
        ctx: dict = {"type": "incident", "id": incident_id}
        try:
            resp = await self._http.get(
                f"{settings.DETECTION_ENGINE_URL}/api/v1/incidents"
            )
            if resp.status_code == 200:
                data = resp.json()
                incidents = data if isinstance(data, list) else data.get("incidents", [])
                match = next(
                    (i for i in incidents if i.get("incident_id") == incident_id or i.get("id") == incident_id),
                    None,
                )
                ctx["incident"] = match
        except Exception as e:
            logger.debug(f"get_incident_context error: {e}")

        try:
            resp = await self._http.get(
                f"{settings.DETECTION_ENGINE_URL}/api/v1/alerts?limit=100"
            )
            if resp.status_code == 200:
                data = resp.json()
                alerts = data if isinstance(data, list) else data.get("alerts", [])
                incident = ctx.get("incident") or {}
                affected = set(incident.get("affected_assets", []))
                related = [a for a in alerts if a.get("asset_id") in affected] if affected else []
                ctx["related_alerts"] = related[: settings.MAX_ALERTS_CONTEXT]
        except Exception as e:
            logger.debug(f"get_incident_context alerts error: {e}")

        return ctx

    async def get_alert_context(self, alert_id: str) -> dict:
        ctx: dict = {"type": "alert", "id": alert_id}
        try:
            resp = await self._http.get(
                f"{settings.DETECTION_ENGINE_URL}/api/v1/alerts?limit=200"
            )
            if resp.status_code == 200:
                data = resp.json()
                alerts = data if isinstance(data, list) else data.get("alerts", [])
                match = next(
                    (a for a in alerts if a.get("alert_id") == alert_id or a.get("id") == alert_id),
                    None,
                )
                ctx["alert"] = match
        except Exception as e:
            logger.debug(f"get_alert_context error: {e}")
        return ctx

    async def get_asset_context(self, asset_id: str) -> dict:
        ctx: dict = {"type": "asset", "id": asset_id}
        try:
            resp = await self._http.get(
                f"{settings.TIMELINE_GRAPH_URL}/api/v1/graph/asset/{asset_id}"
            )
            if resp.status_code == 200:
                ctx["graph"] = resp.json()
        except Exception as e:
            logger.debug(f"get_asset_context graph error: {e}")

        try:
            resp = await self._http.get(
                f"{settings.DETECTION_ENGINE_URL}/api/v1/alerts?limit=200"
            )
            if resp.status_code == 200:
                data = resp.json()
                alerts = data if isinstance(data, list) else data.get("alerts", [])
                ctx["alerts"] = [a for a in alerts if a.get("asset_id") == asset_id][: settings.MAX_ALERTS_CONTEXT]
        except Exception as e:
            logger.debug(f"get_asset_context alerts error: {e}")

        return ctx
    _IOC_PATTERNS = {
        "ip": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
        "hash": re.compile(r"\b[a-fA-F0-9]{32,64}\b"),
        "domain": re.compile(r"\b[a-zA-Z0-9-]+\.[a-zA-Z]{2,}\b"),
    }

    def _extract_iocs(self, question: str) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        for ioc_type in ("ip", "hash", "domain"):
            for m in self._IOC_PATTERNS[ioc_type].finditer(question):
                found.append((ioc_type, m.group(0)))
        return found

    async def check_threat_intel(self, ioc_type: str, value: str) -> dict | None:
        try:
            resp = await self._http.get(
                f"{settings.THREAT_INTEL_URL}/api/v1/intel/lookup",
                params={ioc_type: value},
            )
            if resp.status_code != 200:
                return None
            return resp.json()
        except Exception as e:
            logger.debug(f"check_threat_intel error for {ioc_type}={value}: {e}")
            return None

    async def get_threat_intel_context(self, question: str) -> list[dict]:
        iocs = self._extract_iocs(question)
        if not iocs:
            return []

        import asyncio
        results = await asyncio.gather(
            *(self.check_threat_intel(t, v) for t, v in iocs),
            return_exceptions=True,
        )

        out = []
        for (ioc_type, value), result in zip(iocs, results):
            if isinstance(result, Exception) or result is None:
                continue
            out.append({"ioc_type": ioc_type, "value": value, **result})
        return out
    # ─── General context (free-form question, infer what's relevant) ───────────

    async def get_general_context(self, question: str) -> dict:
        """Fetch a general snapshot of SOC state, lightly informed by question keywords."""
        ctx: dict = {"type": "general"}

        alerts, incidents, predictions, tasks = await self._gather_all()
        ctx["open_alerts_count"] = len([a for a in alerts if a.get("status") == "open"])
        ctx["open_incidents_count"] = len([i for i in incidents if i.get("status") == "open"])
        ctx["recent_alerts"] = alerts[: settings.MAX_ALERTS_CONTEXT]
        ctx["recent_incidents"] = incidents[: settings.MAX_INCIDENTS_CONTEXT]
        ctx["active_predictions"] = predictions[:10]
        ctx["pending_tasks"] = [t for t in tasks if t.get("status") == "pending_approval"][:10]

        # If the question mentions a specific asset ID pattern, try to enrich
        asset_match = re.search(r"\b(host-\d+|asset-[\w-]+)\b", question, re.IGNORECASE)
        if asset_match:
            asset_id = asset_match.group(1)
            ctx["mentioned_asset"] = asset_id
            ctx["mentioned_asset_alerts"] = [a for a in alerts if a.get("asset_id") == asset_id]
        threat_intel_hits = await self.get_threat_intel_context(question)
        if threat_intel_hits:
            ctx["threat_intel_matches"] = threat_intel_hits
        return ctx

    async def _gather_all(self) -> tuple[list, list, list, list]:
        results = await self._safe_gather(
            self._fetch_alerts(),
            self._fetch_incidents(),
            self._fetch_predictions(),
            self._fetch_tasks(),
        )
        return results

    async def _safe_gather(self, *coros) -> tuple:
        import asyncio
        results = await asyncio.gather(*coros, return_exceptions=True)
        return tuple(r if not isinstance(r, Exception) else [] for r in results)

    async def _fetch_alerts(self) -> list:
        try:
            resp = await self._http.get(f"{settings.DETECTION_ENGINE_URL}/api/v1/alerts?limit=50")
            if resp.status_code != 200:
                return []
            data = resp.json()
            return data if isinstance(data, list) else data.get("alerts", [])
        except Exception:
            return []

    async def _fetch_incidents(self) -> list:
        try:
            resp = await self._http.get(f"{settings.DETECTION_ENGINE_URL}/api/v1/incidents?limit=30")
            if resp.status_code != 200:
                return []
            data = resp.json()
            return data if isinstance(data, list) else data.get("incidents", [])
        except Exception:
            return []

    async def _fetch_predictions(self) -> list:
        try:
            resp = await self._http.get(f"{settings.THREAT_DEFENSE_URL}/api/v1/predictions")
            if resp.status_code != 200:
                return []
            data = resp.json()
            return data if isinstance(data, list) else data.get("predictions", [])
        except Exception:
            return []

    async def _fetch_tasks(self) -> list:
        try:
            resp = await self._http.get(f"{settings.AGENT_ORCHESTRATOR_URL}/api/v1/tasks?page_size=30")
            if resp.status_code != 200:
                return []
            data = resp.json()
            return data if isinstance(data, list) else data.get("tasks", [])
        except Exception:
            return []
