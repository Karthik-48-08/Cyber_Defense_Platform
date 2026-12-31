"""SOC investigation history, read-only evidence reports and bounded recovery."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.graph.investigation import ROLES
from app.graph.knowledge import GUIDANCE
from app.investigations import MAX_GENERATIONS
from app.models import ActionLog, AgentTask, Investigation, InvestigationStep

router = APIRouter(prefix="/api/v1")


def summary(case):
    return {key: getattr(case, key) for key in ("incident_id", "status", "generation", "applications",
                                               "response_task_id", "created_at", "updated_at")}


async def require_case(db, incident_id, lock=False):
    case = await db.get(Investigation, str(incident_id), with_for_update=lock)
    if not case:
        raise HTTPException(404, "Investigation not found")
    return case


@router.get("/investigations")
async def list_investigations(application_id: str | None = Query(None, max_length=64),
                              limit: int = Query(50, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    query = select(Investigation).order_by(Investigation.created_at.desc()).limit(limit)
    if application_id:
        query = query.where(cast(Investigation.applications, JSONB).contains([application_id]))
    return [summary(case) for case in await db.scalars(query)]


@router.get("/investigations/{incident_id}")
async def get_investigation(incident_id: UUID, db: AsyncSession = Depends(get_db)):
    case = await require_case(db, incident_id)
    query = select(InvestigationStep).where(InvestigationStep.incident_id == str(incident_id)).order_by(
        InvestigationStep.started_at, InvestigationStep.id
    )
    history = [{**{key: getattr(step, key) for key in ("id", "role", "generation", "attempt", "status", "error",
                                                        "output", "started_at", "finished_at", "duration_ms")},
                "name": ROLES[step.role][0], "responsibility": ROLES[step.role][1]} for step in await db.scalars(query)]
    return {**summary(case), "history": history}


@router.post("/investigations/{incident_id}/retry", status_code=202)
async def retry_investigation(incident_id: UUID, db: AsyncSession = Depends(get_db)):
    case = await require_case(db, incident_id, lock=True)
    if case.status not in {"degraded", "failed"} or case.generation >= MAX_GENERATIONS:
        raise HTTPException(409, "Investigation retry is unavailable")
    case.status = "queued"
    return summary(case)


@router.get("/investigations/{incident_id}/report")
async def report(incident_id: UUID, download: bool = False, db: AsyncSession = Depends(get_db)):
    case = await require_case(db, incident_id)
    if case.report is None:
        raise HTTPException(404, "Report has not been generated")
    result = dict(case.report)
    if case.response_task_id:
        task = await db.get(AgentTask, case.response_task_id)
        if task:
            actions = await db.scalars(select(ActionLog).where(ActionLog.task_id == task.id).order_by(ActionLog.executed_at))
            result["response"] = {**result["response"], "task_id": task.id, "status": task.status.value,
                                  "approved_at": task.approved_at,
                                  "actions": [{"action_type": item.action_type, "status": item.status, "simulated": True,
                                               "executed_at": item.executed_at} for item in actions]}
    if download:
        return JSONResponse(jsonable_encoder(result), headers={
            "Content-Disposition": f'attachment; filename="aegis-incident-{incident_id}.json"'
        })
    return result


@router.get("/investigation-knowledge")
async def list_guidance():
    return [doc.reference() for doc in GUIDANCE.values()]


@router.get("/investigation-knowledge/{document_id}")
async def get_guidance(document_id: str):
    doc = GUIDANCE.get(document_id)
    if not doc:
        raise HTTPException(404, "Knowledge reference not found")
    return doc.reference()
