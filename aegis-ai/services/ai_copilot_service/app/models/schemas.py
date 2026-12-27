from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def _now():
    return datetime.now(timezone.utc)


# ─── Action proposal ────────────────────────────────────────────────────────

ActionType = Literal[
    "block_ip", "isolate_host", "kill_process", "collect_logs",
    "notify_soc", "force_password_reset", "escalate_to_analyst", "enrich_asset",
]
RiskLevel = Literal["low", "medium", "high", "critical"]


class ActionProposalOut(BaseModel):
    id: str
    session_id: str
    action_type: str
    target: str
    reasoning: str
    risk_level: str
    status: str
    orchestrator_task_id: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ActionProposalCreate(BaseModel):
    action_type: ActionType
    target: str
    reasoning: str
    risk_level: RiskLevel = "medium"
    extra_data: dict[str, Any] | None = None


# ─── Messages ─────────────────────────────────────────────────────────────────

class ChatMessageOut(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    action_proposal: dict[str, Any] | None
    referenced_entities: dict[str, Any] | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    context_type: Literal["incident", "alert", "asset"] | None = None
    context_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    message: ChatMessageOut
    action_proposal: ActionProposalOut | None = None
    llm_used: bool


# ─── Sessions ─────────────────────────────────────────────────────────────────

class SessionCreate(BaseModel):
    context_type: Literal["incident", "alert", "asset"] | None = None
    context_id: str | None = None
    title: str | None = None


class SessionOut(BaseModel):
    id: str
    title: str
    context_type: str | None
    context_id: str | None
    created_at: datetime
    updated_at: datetime
    message_count: int = 0

    model_config = {"from_attributes": True}


class SessionDetailOut(SessionOut):
    messages: list[ChatMessageOut] = Field(default_factory=list)
