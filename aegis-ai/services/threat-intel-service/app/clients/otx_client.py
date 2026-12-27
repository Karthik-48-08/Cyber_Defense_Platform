import logging
from datetime import datetime, timezone

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class OTXClient:
    """Thin async client for AlienVault OTX. Fails soft — returns [] on any error
    so the poller/lookups never crash the service (same pattern as Neo4j/Redis)."""

    def __init__(self, api_key: str | None = None, base_url: str | None = None):
        self.api_key = api_key if api_key is not None else settings.OTX_API_KEY
        self.base_url = base_url or settings.OTX_BASE_URL

    def _headers(self) -> dict:
        return {"X-OTX-API-KEY": self.api_key} if self.api_key else {}

    async def get_indicator_reputation(self, ioc_type: str, value: str) -> dict | None:
        """ioc_type: 'IPv4' | 'domain' | 'hostname' | 'file' (hash)"""
        if not self.api_key:
            logger.info("OTX_API_KEY not set — skipping OTX lookup")
            return None

        section = "general"
        url = f"{self.base_url}/indicators/{ioc_type}/{value}/{section}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, headers=self._headers())
                if resp.status_code != 200:
                    return None
                return resp.json()
        except Exception as exc:
            logger.warning("OTX lookup failed for %s %s: %s", ioc_type, value, exc)
            return None

    async def fetch_subscribed_pulses(self, limit: int = 20) -> list[dict]:
        """Pull recent pulses (threat reports) the account subscribes to, used by the
        hourly poller to seed fresh IOCs."""
        if not self.api_key:
            return []

        url = f"{self.base_url}/pulses/subscribed"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    url, headers=self._headers(), params={"limit": limit}
                )
                if resp.status_code != 200:
                    return []
                data = resp.json()
                return data.get("results", [])
        except Exception as exc:
            logger.warning("OTX pulse fetch failed: %s", exc)
            return []

    @staticmethod
    def extract_iocs_from_pulses(pulses: list[dict]) -> list[dict]:
        """Flatten OTX pulse indicator lists into normalized IOC dicts."""
        out = []
        type_map = {
            "IPv4": "ip",
            "IPv6": "ip",
            "domain": "domain",
            "hostname": "domain",
            "URL": "url",
            "FileHash-MD5": "hash",
            "FileHash-SHA1": "hash",
            "FileHash-SHA256": "hash",
        }
        for pulse in pulses:
            for ind in pulse.get("indicators", []):
                mapped_type = type_map.get(ind.get("type"))
                if not mapped_type:
                    continue
                out.append(
                    {
                        "ioc_type": mapped_type,
                        "value": ind.get("indicator"),
                        "source": "otx",
                        "threat_type": pulse.get("name"),
                        "confidence": 0.7,
                        "tags": pulse.get("tags", []),
                        "extra_data": {"pulse_id": pulse.get("id")},
                        "seen_at": datetime.now(tz=timezone.utc).isoformat(),
                    }
                )
        return out
