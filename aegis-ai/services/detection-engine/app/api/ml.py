"""Read-only offline evaluations and recent application shadow observations."""
import logging

import json
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import ApplicationMLObservation
from app.offline_ml.shadow import read_report

router = APIRouter(prefix="/ml")
logger = logging.getLogger(__name__)


@router.get("/refinement")
def refinement():
    path = Path(settings.application_ml_artifact_dir) / "application-refinement.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(404, "No completed refinement experiment") from None


@router.get("/evaluation")
def evaluation(request: Request):
    reports = {}
    for kind in ("application", "public-network"):
        try:
            reports[kind] = read_report(settings.application_ml_artifact_dir, kind)
        except (OSError, ValueError):
            logger.warning("Could not read %s evaluation report", kind)
            reports[kind] = None
    shadow = getattr(request.app.state, "application_shadow", None)
    return {"reports": reports, "shadow_enabled": settings.application_ml_shadow_enabled,
            "active_model_version": shadow.version if shadow else None}


@router.get("/observations")
async def observations(
    application_id: str | None = Query(None, max_length=64),
    event_id: list[str] | None = Query(None, max_length=100),
    limit: int = Query(40, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    model = ApplicationMLObservation
    statement = select(model).order_by(model.observed_at.desc(), model.event_id).limit(limit)
    if application_id:
        statement = statement.where(model.application_id == application_id)
    if event_id:
        statement = statement.where(model.event_id.in_(event_id))
    rows = await db.scalars(statement)
    fields = ("application_id", "asset_id", "occurrence_id", "event_id", "source_timestamp", "simulation_run_id",
              "model_version", "model_name", "prediction", "anomaly_score", "confidence", "signal",
              "feature_evidence", "sigma_alert_ids", "observed_at")
    return [{name: getattr(row, name) for name in fields} for row in rows]
