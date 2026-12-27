from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import IOCRecord
from app.schemas import LookupResponse, EnrichResponse, IntelStats
from app.services import enrichment
from app.services import poller

router = APIRouter(prefix="/api/v1/intel", tags=["threat-intel"])


@router.get("/lookup", response_model=LookupResponse)
async def lookup(
    ip: str | None = Query(None),
    domain: str | None = Query(None),
    file_hash: str | None = Query(None, alias="hash"),
    url: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    provided = [
        ("ip", ip), ("domain", domain), ("hash", file_hash), ("url", url),
    ]
    active = [(t, v) for t, v in provided if v]
    if len(active) != 1:
        raise HTTPException(400, "Provide exactly one of: ip, domain, hash, url")

    ioc_type, value = active[0]
    matches, cache_hit = await enrichment.lookup_ioc(db, ioc_type, value)

    return LookupResponse(
        query=value,
        is_malicious=len(matches) > 0,
        match_count=len(matches),
        matches=matches,
        cache_hit=cache_hit,
    )


@router.get("/alerts/{alert_id}/enrich", response_model=EnrichResponse)
async def enrich_alert(alert_id: str, db: AsyncSession = Depends(get_db)):
    result = await enrichment.enrich_alert(db, alert_id)
    return EnrichResponse(**result)


@router.get("/stats", response_model=IntelStats)
async def stats(db: AsyncSession = Depends(get_db)):
    total = await db.execute(select(func.count(IOCRecord.ioc_id)))
    total_count = total.scalar_one()

    by_source_rows = await db.execute(
        select(IOCRecord.source, func.count(IOCRecord.ioc_id)).group_by(IOCRecord.source)
    )
    by_type_rows = await db.execute(
        select(IOCRecord.ioc_type, func.count(IOCRecord.ioc_id)).group_by(IOCRecord.ioc_type)
    )

    return IntelStats(
        total_iocs=total_count,
        by_source={s.value: c for s, c in by_source_rows.all()},
        by_type={t.value: c for t, c in by_type_rows.all()},
        last_poll_at=poller.last_poll_at,
    )
