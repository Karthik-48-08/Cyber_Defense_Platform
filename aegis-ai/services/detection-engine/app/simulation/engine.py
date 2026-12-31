"""Run fixed fixtures through ingestion and report committed downstream results."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select

from app.config import settings
from app.database import get_db_context
from app.models import Alert, ApplicationReceipt, Incident, SimulationDetectionTiming, SimulationRun
from app.simulation.fixtures import FIXTURE_VERSION, Scenario, make_plan

logger = logging.getLogger(__name__)
ACTIVE_STATES = ("queued", "running")
COLLECTOR_ORIGINS = {"http://telemetry-collector:8002", "http://127.0.0.1:18002"}


def lab_enabled() -> bool:
    return (settings.simulation_lab_enabled and not settings.llm_enabled
            and settings.simulation_collector_url.rstrip("/") in COLLECTOR_ORIGINS)


def lab_endpoint() -> str:
    if not lab_enabled():
        raise RuntimeError("Isolated simulation lab mode is disabled")
    return settings.simulation_collector_url.rstrip("/") + "/api/v1/telemetry/events"


def terminal_status(total: int, acknowledged: int, processed: int) -> str:
    if total and processed == total:
        return "completed"
    return "partial" if acknowledged or processed else "failed"


def receipt_id(response: httpx.Response) -> str:
    if response.status_code != 202:
        raise ValueError("Collector did not accept the event")
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError("Invalid collector receipt")
    ids = body.get("event_ids")
    if (body.get("accepted"), body.get("failed")) != (1, 0) or not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str) or not ids[0]:
        raise ValueError("Invalid collector receipt")
    return ids[0]


async def deliver_events(events, submit, record_receipt, *, retry_delay: float = 0.25):
    """Retry uncertain delivery with the original occurrence and timestamp."""
    for event in events:
        for attempt in range(2):
            try:
                event_id = await submit(event)
            except (ValueError, httpx.HTTPError):
                if attempt == 0:
                    await asyncio.sleep(retry_delay)
                continue
            await record_receipt(event["occurrence_id"], event_id)
            break


def finish_run(run: SimulationRun, processed: int, reason: str) -> None:
    run.status = terminal_status(len(run.events), len(run.acknowledgments), processed)
    run.error = None if run.status == "completed" else reason
    run.finished_at = datetime.now(timezone.utc)


async def processed_count(db, run_id: UUID) -> int:
    return (await db.execute(select(func.count()).select_from(ApplicationReceipt)
                             .where(ApplicationReceipt.simulation_run_id == str(run_id)))).scalar_one()


class SimulationBusy(Exception):
    pass


class SimulationEngine:
    def __init__(self):
        self.jobs: set[asyncio.Task] = set()
        self.lock = asyncio.Lock()

    async def start(self, target: dict, scenario: Scenario, seed: int) -> SimulationRun:
        lab_endpoint()
        async with self.lock:
            if len(self.jobs) >= 3:
                raise SimulationBusy
            run_id, created = uuid4(), datetime.now(timezone.utc)
            events, truth = make_plan(target, scenario, run_id, seed, created)
            run = SimulationRun(
                id=run_id, application_id=target["application_id"], asset_id=target["asset_id"],
                scenario=scenario.value, seed=seed, fixture_version=FIXTURE_VERSION, status="queued",
                events=events, truth=truth, acknowledgments={}, created_at=created,
            )
            async with get_db_context() as db:
                db.add(run)
            task = asyncio.create_task(self._run(run_id), name=f"simulation-{run_id}")
            self.jobs.add(task)
            task.add_done_callback(self.jobs.discard)
            return run

    async def recover(self) -> None:
        if not lab_enabled():
            return
        async with get_db_context() as db:
            runs = (await db.execute(select(SimulationRun).where(SimulationRun.status.in_(ACTIVE_STATES)))).scalars().all()
            for run in runs:
                finish_run(run, await processed_count(db, run.id), "Interrupted by detection service restart")

    async def stop(self) -> None:
        tasks = list(self.jobs)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, run_id: UUID) -> None:
        reason = "Collector acknowledgment or detection processing deadline elapsed"
        interrupted = False
        try:
            async with get_db_context() as db:
                run = await db.get(SimulationRun, run_id)
                run.status = "running"
                events, asset = run.events, run.asset_id
            async with asyncio.timeout(150), httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
                async def submit(event):
                    response = await client.post(lab_endpoint(), json={"source_type": "application", "asset_id": asset, "payload": event})
                    return receipt_id(response)

                async def acknowledge(occurrence, event_id):
                    async with get_db_context() as db:
                        current = await db.get(SimulationRun, run_id)
                        current.acknowledgments = {**current.acknowledgments, occurrence: event_id}

                await deliver_events(events, submit, acknowledge)
                for _ in range(35):
                    async with get_db_context() as db:
                        if await processed_count(db, run_id) == len(events):
                            break
                    await asyncio.sleep(1)
        except asyncio.CancelledError:
            reason, interrupted = "Interrupted by detection service shutdown", True
        except TimeoutError:
            pass
        except Exception:
            reason = "Unexpected simulation processing error"
            logger.exception("Simulation processing failed for run %s", run_id)

        async with get_db_context() as db:
            run = await db.get(SimulationRun, run_id)
            finish_run(run, await processed_count(db, run_id), reason)
        if interrupted:
            raise asyncio.CancelledError


simulation_engine = SimulationEngine()


async def run_results(db, runs: list[SimulationRun], *, details: bool = False) -> list[dict]:
    if not runs:
        return []
    ids = [str(run.id) for run in runs]
    receipt_rows = (await db.execute(select(ApplicationReceipt).where(ApplicationReceipt.simulation_run_id.in_(ids)))).scalars().all()
    alert_rows = (await db.execute(select(Alert).where(Alert.evidence["simulation_run_id"].as_string().in_(ids)))).scalars().all()
    incident_rows = (await db.execute(select(Incident).where(Incident.extra_data["simulation_run_id"].as_string().in_(ids)))).scalars().all()
    timings = {}
    if details:
        timing_rows = (await db.execute(select(SimulationDetectionTiming).where(SimulationDetectionTiming.run_id.in_(ids)))).scalars()
        timings = {(item.run_id, item.occurrence_id): {
            "started_at": item.started_at, "finished_at": item.finished_at, "duration_ms": item.duration_ms,
        } for item in timing_rows}
    receipts, alerts, incidents = defaultdict(dict), defaultdict(list), defaultdict(list)
    for receipt in receipt_rows:
        receipts[(receipt.simulation_run_id, receipt.asset_id)][receipt.occurrence_id] = receipt.event_id
    for alert in alert_rows:
        alerts[(alert.evidence["simulation_run_id"], alert.asset_id)].append(alert)
    for incident in incident_rows:
        for asset in incident.affected_assets:
            incidents[(incident.extra_data["simulation_run_id"], asset)].append(incident)

    output = []
    for run in runs:
        key = (str(run.id), run.asset_id)
        done = receipts[key]
        row = {
            "id": run.id, "status": run.status, "application_id": run.application_id, "asset_id": run.asset_id,
            "scenario": run.scenario, "seed": run.seed, "fixture_version": run.fixture_version,
            "created_at": run.created_at, "finished_at": run.finished_at, "error": run.error,
            "generated_count": len(run.events), "accepted_count": len(done.keys() | run.acknowledgments.keys()),
            "processed_count": len(done), "alert_count": len(alerts[key]), "incident_count": len(incidents[key]),
        }
        if details:
            row["events"] = [{**event, "event_id": done.get(event["occurrence_id"]) or run.acknowledgments.get(event["occurrence_id"]),
                              "processed": event["occurrence_id"] in done,
                              "detection_timing": timings.get((str(run.id), event["occurrence_id"]))} for event in run.events]
            row["alerts"] = [{"id": alert.id, "rule_id": alert.rule_id, "severity": alert.severity,
                              "event_id": alert.source_event_id, "incident_id": alert.incident_id,
                              "created_at": alert.created_at} for alert in alerts[key]]
            row["incidents"] = [{"id": incident.id, "title": incident.title, "severity": incident.severity,
                                 "status": incident.status} for incident in incidents[key]]
        output.append(row)
    return output
