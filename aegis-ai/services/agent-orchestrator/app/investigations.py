"""Durable incident queue, per-stage execution history, and approval handoff."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
from time import perf_counter

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app import kafka
from app.config import get_settings
from app.database import _get_session_factory
from app.graph.evidence import investigation_categories
from app.graph.investigation import run_graph
from app.graph.knowledge import Document
from app.models import AgentTask, Investigation, InvestigationStep, ResponseAudit, TaskStatus
from app.response_audit import record_response

logger = logging.getLogger(__name__)
MAX_GENERATIONS = 3
READY = ("queued", "running")


def now():
    return datetime.now(timezone.utc)


async def enqueue(db, incident_id):
    result = await db.execute(insert(Investigation).values(incident_id=incident_id)
                              .on_conflict_do_nothing(index_elements=["incident_id"])
                              .returning(Investigation.incident_id))
    await db.commit()
    return result.scalar_one_or_none() is not None


class Audit:
    def __init__(self, factory, incident_id, generation):
        self.factory, self.incident_id, self.generation = factory, incident_id, generation
        self.clocks = {}

    async def start(self, role, attempt):
        async with self.factory.begin() as db:
            step = InvestigationStep(incident_id=self.incident_id, generation=self.generation, role=role,
                                     attempt=attempt, status="running")
            db.add(step)
            await db.flush()
        self.clocks[step.id] = perf_counter()
        return step.id

    async def finish(self, key, status, *, output=None, error=None):
        duration = round((perf_counter() - self.clocks.pop(key)) * 1000)
        async with self.factory.begin() as db:
            item = await db.get(InvestigationStep, key)
            item.status, item.output, item.error = status, output, error
            item.finished_at, item.duration_ms = now(), duration
            if item.role == "monitor" and output:
                case = await db.get(Investigation, self.incident_id)
                case.applications = sorted(set(output.get("targets", {}).values()))


async def historical_documents(factory, incident_id):
    async with factory() as db:
        cases = (await db.scalars(select(Investigation).where(
            Investigation.incident_id != incident_id, Investigation.report.is_not(None),
            Investigation.status.in_(("completed", "degraded"))
        ).order_by(Investigation.updated_at.desc()).limit(30))).all()
    docs = []
    for case in cases:
        report = case.report
        investigation = report.get("investigation", {})
        categories = investigation_categories(investigation.get("timeline", []), set(investigation.get("confirmed_event_ids", [])))
        if report.get("simulation_run_id") and categories and case.applications:
            docs.append(Document(f"lab-{case.incident_id}", "Prior laboratory incident",
                                 f"A prior laboratory incident contained verified {', '.join(categories)} telemetry.",
                                 tuple(categories), tuple(case.applications), case.incident_id))
    return docs


async def process(factory, incident_id):
    # The lock survives commits from the audit sessions without hiding their progress.
    async with factory.begin() as lock:
        if not await lock.scalar(select(func.pg_try_advisory_xact_lock(func.hashtextextended(incident_id, 67)))):
            return
        async with factory.begin() as db:
            case = await db.get(Investigation, incident_id, with_for_update=True)
            if case.status not in READY:
                return
            await db.execute(update(InvestigationStep).where(InvestigationStep.incident_id == incident_id,
                                                            InvestigationStep.status == "running").values(
                status="interrupted", finished_at=now(), error="Execution was interrupted and can be retried."
            ))
            if case.generation >= MAX_GENERATIONS:
                case.status = "failed"
                return
            case.generation += 1
            case.status = "running"
            generation = case.generation

        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                state = await run_graph(incident_id, get_settings(), client, await historical_documents(factory, incident_id),
                                        Audit(factory, incident_id, generation))
        except Exception:
            logger.warning("Investigation will retry after an orchestration or storage error")
            await asyncio.sleep(1)
            return

        report = state.get("report")
        proposal = state.get("response") or {}
        message = None
        async with factory.begin() as db:
            case = await db.get(Investigation, incident_id, with_for_update=True)
            if report:
                case.applications = report["application_ids"]
                case.report = report
                case.status = "degraded" if report["limitations"] else "completed"
            else:
                case.status = "failed"

            if report and proposal.get("status") == "pending_approval" and not case.response_task_id:
                previous = await db.scalar(select(AgentTask).where(AgentTask.incident_id == incident_id)
                                           .order_by(AgentTask.created_at).limit(1))
                if previous:
                    case.response_task_id = previous.id
                else:
                    incident = proposal["incident"]
                    task = AgentTask(incident_id=incident_id, incident_title=incident["title"], severity=incident["severity"],
                                     extra_data=incident, triage=proposal["triage"], selected_playbook=proposal["playbook"],
                                     playbook_steps=proposal["steps"], status=TaskStatus.PENDING_APPROVAL)
                    db.add(task)
                    await db.flush()
                    case.response_task_id = task.id
                    record_response(db, task, "proposed")
                    record_response(db, task, "pending_approval", previous="proposed")
                    message = {"task_id": task.id, "incident_id": incident_id, "tier": "supervised", "playbook": task.selected_playbook}
        if message:
            await kafka.publish("aegis.response.proposed", message, key=message["task_id"])


async def investigation_worker():
    factory = _get_session_factory()
    while True:
        try:
            await fail_abandoned_simulations(factory)
            async with factory() as db:
                ids = (await db.scalars(select(Investigation.incident_id).where(
                    Investigation.status.in_(READY), Investigation.updated_at < now() - timedelta(seconds=2)
                ).order_by(Investigation.updated_at).limit(8))).all()
            for incident_id in ids:
                await process(factory, incident_id)
        except Exception:
            logger.warning("Investigation worker could not reach storage; retrying")
            await asyncio.sleep(3)
        await asyncio.sleep(1)


async def fail_abandoned_simulations(factory):
    cutoff = now() - timedelta(seconds=get_settings().execution_timeout + 60)
    async with factory.begin() as db:
        records = await db.scalars(select(AgentTask).where(
            AgentTask.status == TaskStatus.EXECUTING,
            AgentTask.id.in_(select(ResponseAudit.task_id).where(
                ResponseAudit.stage == "simulating", ResponseAudit.occurred_at < cutoff
            )),
        ).with_for_update(skip_locked=True))
        for task in records:
            task.status = TaskStatus.FAILED
            record_response(db, task, "failed_execution", previous="executing",
                            reason="Simulation was interrupted. No automatic replay was performed.")
