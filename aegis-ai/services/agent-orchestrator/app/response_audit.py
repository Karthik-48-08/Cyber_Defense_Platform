"""Append-only response transitions in the same transaction as task changes."""
from datetime import datetime, timezone

from app.models import ResponseAudit


def record_response(db, task, stage, *, actor=None, previous=None, reason=None):
    db.add(ResponseAudit(task_id=task.id, incident_id=task.incident_id, stage=stage,
                         previous_status=previous, actor_id=str(actor.id) if actor else None,
                         actor_name=actor.username if actor else None, actor_role=actor.role if actor else None,
                         reason=reason, occurred_at=datetime.now(timezone.utc)))
