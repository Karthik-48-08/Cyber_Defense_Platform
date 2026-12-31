"""
Detection Engine — API Routes

GET  /health
GET  /stats
POST /events/analyze          — submit event for immediate analysis
GET  /rules                   — list all loaded rules
GET  /rules/{rule_id}
PATCH /rules/{rule_id}        — enable/disable, adjust severity
GET  /alerts                  — list alerts (paginated, filterable)
GET  /alerts/{alert_id}
PATCH /alerts/{alert_id}
GET  /incidents               — list incidents
GET  /incidents/{incident_id}
PATCH /incidents/{incident_id}
GET  /models                  — ML model status
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import cast, select, func, desc
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.config import settings
from app.models import Alert, Incident, DetectionRule, AlertStatus, IncidentStatus, Severity
from app.schemas import (
    RuleRead, RuleUpdate,
    AlertRead, AlertUpdate,
    IncidentRead, IncidentUpdate,
    DetectionStats,
)
from app.mitre_data import TACTICS, TACTIC_LABELS, TECHNIQUES


router = APIRouter()
MONITORED_APPLICATIONS = json.loads(
    (Path(__file__).resolve().parents[1] / "monitored_applications.json").read_text(encoding="utf-8")
)


@router.get("/monitored-applications")
async def list_monitored_applications(db: AsyncSession = Depends(get_db)):
    asset_ids = [application["asset_id"] for application in MONITORED_APPLICATIONS]
    rows = await db.execute(
        select(Alert.asset_id, func.count(), func.count().filter(Alert.status == AlertStatus.OPEN))
        .where(Alert.asset_id.in_(asset_ids))
        .group_by(Alert.asset_id)
    )
    counts = {asset_id: (total, opened) for asset_id, total, opened in rows.all()}
    return [
        {**application, "alert_count": counts.get(application["asset_id"], (0, 0))[0],
         "open_alert_count": counts.get(application["asset_id"], (0, 0))[1]}
        for application in MONITORED_APPLICATIONS
    ]

# Pipeline injected at startup (see main.py)
_pipeline = None


def set_pipeline(pipeline) -> None:
    global _pipeline
    _pipeline = pipeline


def get_pipeline():
    if _pipeline is None:
        raise HTTPException(status_code=503, detail="Detection pipeline not initialised")
    return _pipeline


# ── Health ─────────────────────────────────────────────────────────────────────

@router.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": "detection-engine",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ── Stats ──────────────────────────────────────────────────────────────────────

@router.get("/stats", response_model=DetectionStats)
async def get_stats(db: AsyncSession = Depends(get_db)):
    pipeline = get_pipeline()

    # Total alerts
    total_alerts = (await db.execute(select(func.count()).select_from(Alert))).scalar() or 0
    open_alerts = (
        await db.execute(
            select(func.count()).select_from(Alert).where(Alert.status == AlertStatus.OPEN)
        )
    ).scalar() or 0
    suppressed = (
        await db.execute(
            select(func.count()).select_from(Alert).where(Alert.status == AlertStatus.SUPPRESSED)
        )
    ).scalar() or 0

    # Incidents
    total_incidents = (await db.execute(select(func.count()).select_from(Incident))).scalar() or 0
    open_incidents = (
        await db.execute(
            select(func.count()).select_from(Incident).where(
                Incident.status == IncidentStatus.OPEN
            )
        )
    ).scalar() or 0

    # Rules
    rules_loaded = pipeline.sigma.rule_count

    # ML status
    ml_trained = pipeline.ml.is_any_model_trained()

    # Alerts in last hour
    from datetime import timedelta
    one_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    alerts_last_hour = (
        await db.execute(
            select(func.count()).select_from(Alert).where(Alert.created_at >= one_hour_ago)
        )
    ).scalar() or 0

    return DetectionStats(
        total_alerts=total_alerts,
        open_alerts=open_alerts,
        suppressed_alerts=suppressed,
        total_incidents=total_incidents,
        open_incidents=open_incidents,
        rules_loaded=rules_loaded,
        ml_model_trained=ml_trained,
        alerts_last_hour=alerts_last_hour,
    )


# ── On-demand event analysis ───────────────────────────────────────────────────

@router.post("/events/analyze")
async def analyze_event(
    event: dict[str, Any],
    db: AsyncSession = Depends(get_db),
):
    """Submit a single normalised event for immediate detection pipeline run."""
    if event.get("simulation_run_id"):
        raise HTTPException(status_code=422, detail="Simulation events must enter through the telemetry collector")
    pipeline = get_pipeline()
    alerts = await pipeline.process_event(event, db)
    return {
        "alerts_created": len(alerts),
        "alerts": alerts,
    }


# ── Rules ──────────────────────────────────────────────────────────────────────

@router.get("/rules", response_model=list[RuleRead])
async def list_rules(
    enabled: Optional[bool] = None,
    rule_type: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    q = select(DetectionRule)
    if enabled is not None:
        q = q.where(DetectionRule.enabled == enabled)
    if rule_type:
        q = q.where(DetectionRule.rule_type == rule_type)
    q = q.offset(skip).limit(limit).order_by(DetectionRule.created_at.desc())
    result = await db.execute(q)
    return result.scalars().all()


@router.get("/rules/{rule_id}", response_model=RuleRead)
async def get_rule(rule_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(DetectionRule).where(DetectionRule.rule_id == rule_id)
    )
    rule = result.scalar_one_or_none()
    if not rule:
        raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found")
    return rule


async def require_catalog_reviewer(request: Request):
    bearer = request.headers.get("Authorization")
    if not bearer and (token := request.cookies.get("aegis_soc_session")):
        if request.headers.get("Origin") not in {origin.strip() for origin in settings.soc_session_origins.split(",")}:
            raise HTTPException(403, "SOC session origin rejected")
        bearer = f"Bearer {token}"
    if not bearer:
        raise HTTPException(401, "Sign in to the SOC")
    try:
        async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
            response = await client.get(settings.gateway_url.rstrip("/") + "/api/v1/auth/me",
                                        headers={"Authorization": bearer})
        if response.status_code in {401, 403}:
            raise HTTPException(401, "SOC session is invalid or expired")
        response.raise_for_status()
        user = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "SOC authentication is unavailable") from None
    if user.get("must_change_password") or user.get("role") not in {"soc_lead", "admin"}:
        raise HTTPException(403, "SOC reviewer access required")


@router.patch("/rules/{rule_id}", response_model=RuleRead, dependencies=[Depends(require_catalog_reviewer)])
async def update_rule(
    rule_id: str,
    update: RuleUpdate,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(DetectionRule).where(DetectionRule.rule_id == rule_id)
    )
    rule = result.scalar_one_or_none()
    if not rule:
        raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found")

    if update.enabled is not None:
        rule.enabled = update.enabled
    if update.severity is not None:
        rule.severity = update.severity

    await db.flush()
    await db.refresh(rule)
    effective = (rule.enabled, rule.severity.value)
    await db.commit()
    if _pipeline is not None:
        _pipeline.rule_policy[rule.rule_id] = effective
    return rule

# ── MITRE ATT&CK Coverage ──────────────────────────────────────────────────────

@router.get("/mitre/coverage")
async def get_mitre_coverage(db: AsyncSession = Depends(get_db)):
    """
    Merges the static MITRE ATT&CK matrix with live DetectionRule data.
    Returns tactics in matrix order, each with its techniques annotated with
    whatever rule coverage currently exists (hit counts, enabled state, rule ids).
    """
    result = await db.execute(select(DetectionRule))
    rules = result.scalars().all()

    rules_by_technique: dict[str, list[DetectionRule]] = {}
    for rule in rules:
        if not rule.mitre_technique:
            continue
        rules_by_technique.setdefault(rule.mitre_technique, []).append(rule)

    tactics_out = []
    total_covered = 0
    total_techniques = 0

    for tactic_key in TACTICS:
        techniques_out = []
        for tech_id, tech_meta in TECHNIQUES.items():
            if tech_meta["tactic"] != tactic_key:
                continue
            total_techniques += 1

            matching_rules = rules_by_technique.get(tech_id, [])
            covered = len(matching_rules) > 0
            if covered:
                total_covered += 1

            techniques_out.append({
                "technique_id": tech_id,
                "name": tech_meta["name"],
                "covered": covered,
                "rule_count": len(matching_rules),
                "total_hits": sum(r.hit_count for r in matching_rules),
                "any_enabled": any(r.enabled for r in matching_rules) if matching_rules else False,
                "rules": [
                    {
                        "rule_id": r.rule_id,
                        "title": r.title,
                        "enabled": r.enabled,
                        "hit_count": r.hit_count,
                        "severity": r.severity.value if r.severity else None,
                    }
                    for r in matching_rules
                ],
            })

        techniques_out.sort(key=lambda t: (-t["total_hits"], t["technique_id"]))

        tactics_out.append({
            "tactic": tactic_key,
            "label": TACTIC_LABELS[tactic_key],
            "techniques": techniques_out,
            "covered_count": sum(1 for t in techniques_out if t["covered"]),
            "total_count": len(techniques_out),
        })

    return {
        "tactics": tactics_out,
        "summary": {
            "total_techniques": total_techniques,
            "covered_techniques": total_covered,
            "coverage_pct": round(100 * total_covered / total_techniques, 1) if total_techniques else 0,
        },
    }

# ── Alerts ─────────────────────────────────────────────────────────────────────

@router.get("/alerts", response_model=list[AlertRead])
async def list_alerts(
    status: Optional[AlertStatus] = None,
    severity: Optional[Severity] = None,
    asset_id: Optional[str] = None,
    rule_id: Optional[str] = None,
    category: Annotated[Optional[str], Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")] = None,
    hours: Annotated[Optional[int], Query(ge=1, le=720)] = None,
    simulation_run_id: Optional[uuid.UUID] = None,
    incident_id: Optional[uuid.UUID] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    q = select(Alert)
    if status:
        q = q.where(Alert.status == status)
    if severity:
        q = q.where(Alert.severity == severity)
    if asset_id:
        q = q.where(Alert.asset_id == asset_id)
    if rule_id:
        q = q.where(Alert.rule_id == rule_id)
    if category:
        q = q.where(Alert.evidence["category"].as_string() == category)
    if simulation_run_id:
        q = q.where(Alert.evidence["simulation_run_id"].as_string() == str(simulation_run_id))
    if incident_id:
        q = q.where(Alert.incident_id == incident_id)
    if hours is not None:
        q = q.where(func.coalesce(Alert.source_timestamp, Alert.created_at) >= datetime.now(timezone.utc) - timedelta(hours=hours))
    q = q.offset(skip).limit(limit).order_by(desc(Alert.created_at))
    result = await db.execute(q)
    return result.scalars().all()


@router.get("/alerts/{alert_id}", response_model=AlertRead)
async def get_alert(alert_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Alert).where(Alert.id == alert_id))
    alert = result.scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    return alert


@router.patch("/alerts/{alert_id}", response_model=AlertRead)
async def update_alert(
    alert_id: uuid.UUID,
    update: AlertUpdate,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Alert).where(Alert.id == alert_id))
    alert = result.scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")

    if update.status is not None:
        alert.status = update.status

    await db.flush()
    await db.refresh(alert)
    return alert


# ── Incidents ──────────────────────────────────────────────────────────────────

@router.get("/incidents", response_model=list[IncidentRead])
async def list_incidents(
    status: Optional[IncidentStatus] = None,
    severity: Optional[Severity] = None,
    asset_id: Optional[str] = None,
    category: Annotated[Optional[str], Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")] = None,
    hours: Annotated[Optional[int], Query(ge=1, le=720)] = None,
    simulation_run_id: Optional[uuid.UUID] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    q = select(Incident)
    if status:
        q = q.where(Incident.status == status)
    if severity:
        q = q.where(Incident.severity == severity)
    if asset_id:
        q = q.where(cast(Incident.affected_assets, JSONB).contains([asset_id]))
    if simulation_run_id:
        q = q.where(Incident.extra_data["simulation_run_id"].as_string() == str(simulation_run_id))
    if category:
        evidence = select(Alert.id).where(Alert.incident_id == Incident.id, Alert.evidence["category"].as_string() == category)
        if asset_id:
            evidence = evidence.where(Alert.asset_id == asset_id)
        q = q.where(evidence.exists())
    if hours is not None:
        q = q.where(Incident.last_seen >= datetime.now(timezone.utc) - timedelta(hours=hours))
    q = q.offset(skip).limit(limit).order_by(desc(Incident.created_at))
    result = await db.execute(q)
    return result.scalars().all()


@router.get("/incidents/{incident_id}", response_model=IncidentRead)
async def get_incident(incident_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Incident).where(Incident.id == incident_id))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@router.patch("/incidents/{incident_id}", response_model=IncidentRead)
async def update_incident(
    incident_id: uuid.UUID,
    update: IncidentUpdate,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Incident).where(Incident.id == incident_id))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    if update.status is not None:
        incident.status = update.status
    if update.description is not None:
        incident.description = update.description

    await db.flush()
    await db.refresh(incident)
    return incident


# ── ML Models ─────────────────────────────────────────────────────────────────

@router.get("/models")
async def get_model_status():
    pipeline = get_pipeline()
    return {
        "models": pipeline.ml.get_model_info(),
        "contamination": pipeline.ml.contamination,
        "min_samples": pipeline.ml.min_samples,
    }
