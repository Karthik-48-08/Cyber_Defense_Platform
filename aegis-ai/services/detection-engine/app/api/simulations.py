from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, UUID4
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes import MONITORED_APPLICATIONS
from app.database import get_db
from app.models import SimulationDataset, SimulationRun
from app.simulation.datasets import archive, snapshot
from app.simulation.engine import SimulationBusy, lab_enabled, run_results, simulation_engine
from app.simulation.fixtures import DESCRIPTIONS, FIXTURE_VERSION, TARGET_IDS, Scenario

router = APIRouter(prefix="/simulations", tags=["Simulation lab"])
TARGETS = {app["application_id"]: app for app in MONITORED_APPLICATIONS if app["application_id"] in TARGET_IDS}


def require_lab():
    if not lab_enabled():
        raise HTTPException(403, "Enable isolated simulation lab mode to use this endpoint")


def require_local_mutation(request: Request):
    require_lab()
    if origin := request.headers.get("origin"):
        parsed = urlsplit(origin)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password:
            raise HTTPException(403, "Simulation mutations require a local origin")


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: Literal["aegis-demo-store", "aegis-employee-portal"]
    scenario: Scenario
    seed: int = Field(1, ge=0, le=2147483647, strict=True)


class DatasetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[UUID4] | None = Field(None, max_length=50)
    include_live: bool = True


@router.get("/config")
async def config():
    return {"enabled": lab_enabled(), "fixture_version": FIXTURE_VERSION, "targets": list(TARGETS.values()),
            "scenarios": [{"id": scenario, "name": name, "description": description}
                          for scenario, (name, description) in DESCRIPTIONS.items()]}


@router.post("/runs", status_code=202, dependencies=[Depends(require_local_mutation)])
async def start_run(body: StartRequest):
    target = TARGETS.get(body.application_id)
    if not target:
        raise HTTPException(422, "The application is missing from the lab registry")
    try:
        run = await simulation_engine.start(target, body.scenario, body.seed)
    except SimulationBusy:
        raise HTTPException(429, "The lab is already running three simulations") from None
    return {"id": run.id, "status": "queued"}


@router.get("/runs", dependencies=[Depends(require_lab)])
async def history(db: AsyncSession = Depends(get_db)):
    runs = (await db.execute(select(SimulationRun).order_by(SimulationRun.created_at.desc()).limit(30))).scalars().all()
    return await run_results(db, runs)


@router.get("/runs/{run_id}", dependencies=[Depends(require_lab)])
async def describe_run(run_id: UUID, db: AsyncSession = Depends(get_db)):
    run = await db.get(SimulationRun, run_id)
    if not run:
        raise HTTPException(404, "Simulation run not found")
    return (await run_results(db, [run], details=True))[0]


@router.post("/datasets", status_code=201, dependencies=[Depends(require_local_mutation)])
async def create_dataset(body: DatasetRequest, db: AsyncSession = Depends(get_db)):
    try:
        result = await snapshot(db, [app["asset_id"] for app in TARGETS.values()], body.run_ids, body.include_live)
    except httpx.HTTPError:
        raise HTTPException(503, "The live telemetry sample is temporarily unavailable") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return result.manifest


@router.get("/datasets", dependencies=[Depends(require_lab)])
async def list_datasets(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(SimulationDataset.manifest).order_by(SimulationDataset.created_at.desc()).limit(20))
    return result.scalars().all()


@router.get("/datasets/{dataset_id}/export", dependencies=[Depends(require_lab)])
async def export_dataset(dataset_id: UUID, format: Literal["jsonl", "csv"] = "jsonl", db: AsyncSession = Depends(get_db)):
    dataset = await db.get(SimulationDataset, dataset_id)
    if not dataset:
        raise HTTPException(404, "Dataset snapshot not found")
    return Response(archive(dataset, format), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="aegis-dataset-{dataset_id}-{format}.zip"',
        "Cache-Control": "no-store",
    })
