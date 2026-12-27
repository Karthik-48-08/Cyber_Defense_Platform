import asyncio
import logging
from datetime import datetime, timezone

from app.clients.otx_client import OTXClient
from app.clients.abusech_client import AbuseChClient
from app.config import settings
from app.database import AsyncSessionLocal
from app.services.enrichment import upsert_iocs

logger = logging.getLogger(__name__)

last_poll_at: datetime | None = None


async def run_poll_cycle() -> int:
    """Fetches fresh IOCs from all sources and upserts them. Returns count written.
    Any single source failing does not block the others (each client fails soft)."""
    global last_poll_at
    otx = OTXClient()
    abusech = AbuseChClient()

    pulses = await otx.fetch_subscribed_pulses()
    otx_iocs = OTXClient.extract_iocs_from_pulses(pulses) or []
    abusech_iocs = await abusech.fetch_all() or []

    all_iocs = otx_iocs + abusech_iocs
    written = 0
    if all_iocs:
        async with AsyncSessionLocal() as db:
            written = await upsert_iocs(db, all_iocs)

    last_poll_at = datetime.now(tz=timezone.utc)
    logger.info(
        "Poll cycle complete: %d OTX, %d abuse.ch, %d total written",
        len(otx_iocs), len(abusech_iocs), written,
    )
    return written


async def poller_loop():
    """Runs forever, polling every POLL_INTERVAL_SECONDS. Started as a background
    task on app startup — never crashes the service on feed errors."""
    while True:
        try:
            await run_poll_cycle()
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Poll cycle failed: %s", exc, exc_info=True)
        await asyncio.sleep(settings.POLL_INTERVAL_SECONDS)
