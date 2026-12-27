import logging
from datetime import datetime, timezone

import httpx
import re
from app.config import settings

logger = logging.getLogger(__name__)
_IP_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")

class AbuseChClient:
    """Client for abuse.ch's feeds:
    - Feodo Tracker: known botnet C2 IPs (keyless)
    - URLhaus: recently submitted malicious URLs (requires a free Auth-Key
      since abuse.ch's 2025 policy change — get one at https://auth.abuse.ch/)
    Fails soft — returns [] on any error."""

    def __init__(
        self,
        feodo_url: str | None = None,
        urlhaus_url: str | None = None,
        auth_key: str | None = None,
    ):
        self.feodo_url = feodo_url or settings.ABUSECH_FEODO_URL
        self.urlhaus_url = urlhaus_url or settings.ABUSECH_URLHAUS_URL
        self.auth_key = auth_key if auth_key is not None else settings.ABUSECH_AUTH_KEY

    async def fetch_feodo_ips(self) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(self.feodo_url)
                if resp.status_code != 200:
                    return []
                entries = resp.json()
        except Exception as exc:
            logger.warning("Feodo Tracker fetch failed: %s", exc)
            return []

        now = datetime.now(tz=timezone.utc).isoformat()
        out = []
        for e in entries:
            ip = e.get("ip_address")
            if not ip:
                continue
            out.append(
                {
                    "ioc_type": "ip",
                    "value": ip,
                    "source": "abusech_feodo",
                    "threat_type": e.get("malware", "botnet_c2"),
                    "confidence": 0.9,
                    "tags": [e.get("malware")] if e.get("malware") else [],
                    "extra_data": {"port": e.get("port"), "status": e.get("status")},
                    "seen_at": now,
                }
            )
        return out

    async def fetch_urlhaus_recent(self, limit: int = 100) -> list[dict]:
        if not self.auth_key:
            logger.info("ABUSECH_AUTH_KEY not set — skipping URLhaus (get one free at https://auth.abuse.ch/)")
            return []

        url = f"{self.urlhaus_url.rstrip('/')}/limit/{limit}/"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers={"Auth-Key": self.auth_key})
                if resp.status_code != 200:
                    logger.warning("URLhaus returned %s", resp.status_code)
                    return []
                data = resp.json()
        except Exception as exc:
            logger.warning("URLhaus fetch failed: %s", exc)
            return []

        if data.get("query_status") != "ok":
            return []

        now = datetime.now(tz=timezone.utc).isoformat()
        out = []
        for e in data.get("urls", []):
            out.append(
                {
                    "ioc_type": "url",
                    "value": e.get("url"),
                    "source": "abusech_urlhaus",
                    "threat_type": e.get("threat", "malware_url"),
                    "confidence": 0.85,
                    "tags": e.get("tags", []) or [],
                    "extra_data": {"host": e.get("host"), "urlhaus_id": e.get("id")},
                    "seen_at": now,
                }
            )
            host = e.get("host")
            host = e.get("host")
            if host:
                host_type = "ip" if _IP_RE.match(host) else "domain"
                out.append(
                    {
                        "ioc_type": host_type,
                        "value": host,
                        "source": "abusech_urlhaus",
                        "threat_type": e.get("threat", "malware_host"),
                        "confidence": 0.6,
                        "tags": e.get("tags", []) or [],
                        "extra_data": {"urlhaus_id": e.get("id")},
                        "seen_at": now,
                    }
                )
        return out

    async def fetch_all(self) -> list[dict]:
        feodo = await self.fetch_feodo_ips() or []
        urlhaus = await self.fetch_urlhaus_recent() or []
        return feodo + urlhaus