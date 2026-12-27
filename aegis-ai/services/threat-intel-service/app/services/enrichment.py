import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import IOCRecord, EnrichmentLog, IOCType, IOCSource
from app.redis_client import cache_get, cache_set

logger = logging.getLogger(__name__)


async def upsert_iocs(db: AsyncSession, iocs: list[dict]) -> int:
    """Insert new IOCs, bump last_seen on existing ones. Returns count written."""
    now = datetime.now(tz=timezone.utc)
    written = 0
    for item in iocs:
        try:
            ioc_type = IOCType(item["ioc_type"])
            source = IOCSource(item["source"])
        except ValueError:
            continue

        existing = await db.execute(
            select(IOCRecord).where(
                IOCRecord.value == item["value"],
                IOCRecord.ioc_type == ioc_type,
                IOCRecord.source == source,
            )
        )
        row = existing.scalar_one_or_none()
        if row:
            row.last_seen = now
            row.confidence = max(row.confidence, item.get("confidence", 0.5))
        else:
            db.add(
                IOCRecord(
                    ioc_type=ioc_type,
                    value=item["value"],
                    source=source,
                    threat_type=item.get("threat_type"),
                    confidence=item.get("confidence", 0.5),
                    tags=item.get("tags"),
                    extra_data=item.get("extra_data"),
                    first_seen=now,
                    last_seen=now,
                )
            )
        written += 1
    await db.commit()
    return written


def _to_dict(m: IOCRecord) -> dict:
    return {
        "ioc_id": m.ioc_id,
        "ioc_type": m.ioc_type.value,
        "value": m.value,
        "source": m.source.value,
        "threat_type": m.threat_type,
        "confidence": m.confidence,
        "tags": m.tags,
        "first_seen": m.first_seen.isoformat(),
        "last_seen": m.last_seen.isoformat(),
    }


async def lookup_ioc(db: AsyncSession, ioc_type: str, value: str) -> tuple[list[dict], bool]:
    """Look up an IOC value, checking Redis cache first. Returns (matches, cache_hit).
    Always returns normalized dicts, never ORM objects, so callers don't need to
    branch on cache hit vs miss."""
    cache_key = f"intel:lookup:{ioc_type}:{value}"
    cached = await cache_get(cache_key)
    if cached is not None:
        return cached, True

    result = await db.execute(
        select(IOCRecord).where(IOCRecord.ioc_type == ioc_type, IOCRecord.value == value)
    )
    matches = [_to_dict(m) for m in result.scalars().all()]
    await cache_set(cache_key, matches)
    return matches, False


async def enrich_alert(db: AsyncSession, alert_id: str) -> dict:
    """Fetches an alert from Detection Engine, extracts candidate IOCs from its
    evidence, and matches them against stored IOCs."""
    alert = await _fetch_alert(alert_id)
    candidates = _extract_candidates(alert) if alert else []

    matched: list[dict] = []
    for ioc_type, value in candidates:
        rows, _ = await lookup_ioc(db, ioc_type, value)
        matched.extend(rows)

    db.add(
        EnrichmentLog(
            alert_id=alert_id,
            matched_iocs=[m["value"] for m in matched],
            match_count=len(matched),
            extra_data={"candidates_checked": len(candidates)},
        )
    )
    await db.commit()

    return {
        "alert_id": alert_id,
        "match_count": len(matched),
        "matches": matched,
        "enriched": alert is not None,
    }


async def _fetch_alert(alert_id: str) -> dict | None:
    url = f"{settings.DETECTION_ENGINE_URL}/api/v1/alerts/{alert_id}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            return resp.json()
    except Exception as exc:
        logger.warning("Could not fetch alert %s from Detection Engine: %s", alert_id, exc)
        return None


def _extract_candidates(alert: dict) -> list[tuple[str, str]]:
    """Pulls plausible IP/domain/hash values out of an alert's evidence blob."""
    import re

    evidence = str(alert.get("evidence", ""))
    ip_re = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
    domain_re = re.compile(r"\b[a-zA-Z0-9-]+\.[a-zA-Z]{2,}\b")
    hash_re = re.compile(r"\b[a-fA-F0-9]{32,64}\b")

    out: list[tuple[str, str]] = []
    out += [("ip", m) for m in set(ip_re.findall(evidence))]
    out += [("hash", m) for m in set(hash_re.findall(evidence))]
    out += [("domain", m) for m in set(domain_re.findall(evidence))]
    return out
