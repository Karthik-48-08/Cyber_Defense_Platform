"""Idempotency and provenance at the application Kafka consumer boundary."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models import Alert, ApplicationReceipt, SimulationRun


def matches_plan(event: dict, planned: dict) -> bool:
    for field in ("application_id", "environment", "occurrence_id", "category", "operation", "outcome", "simulation_run_id", "features"):
        if event.get(field) != planned.get(field):
            return False
    try:
        return datetime.fromisoformat(event["timestamp"]) == datetime.fromisoformat(planned["timestamp"])
    except (KeyError, TypeError, ValueError):
        return False


async def claim_application_event(db, event: dict) -> bool:
    """Claim a stable occurrence within the same transaction that persists its alerts."""
    if event.get("source_type") != "application" or not event.get("occurrence_id"):
        return not event.get("simulation_run_id")

    app, asset, occurrence, event_id = (event.get(key) for key in ("application_id", "asset_id", "occurrence_id", "event_id"))
    if not all(isinstance(value, str) and value for value in (app, asset, occurrence, event_id)):
        return False
    run_id = event.get("simulation_run_id")
    if run_id:
        try:
            run = await db.get(SimulationRun, UUID(run_id))
        except (ValueError, TypeError, AttributeError):
            return False
        if not run or (app, asset) != (run.application_id, run.asset_id) or not any(matches_plan(event, item) for item in run.events):
            return False

    statement = insert(ApplicationReceipt).values(
        application_id=app, asset_id=asset, occurrence_id=occurrence, event_id=event_id, simulation_run_id=run_id,
    ).on_conflict_do_nothing(index_elements=["application_id", "asset_id", "occurrence_id"]).returning(ApplicationReceipt.occurrence_id)
    result = await db.execute(statement)
    if not result.scalar_one_or_none():
        return False
    if not run_id:
        # Index alerts from before the receipt table was introduced when a legacy event is retried.
        previous = await db.execute(select(Alert.id).where(Alert.asset_id == asset, Alert.source_event_id == event_id).limit(1))
        if previous.scalar_one_or_none():
            return False
    return True
