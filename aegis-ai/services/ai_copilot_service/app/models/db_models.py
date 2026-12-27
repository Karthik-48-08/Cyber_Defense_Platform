import uuid
from datetime import datetime, timezone

from sqlalchemy import String, DateTime, JSON, Text, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _now():
    return datetime.now(timezone.utc)


def _uuid():
    return str(uuid.uuid4())


class CopilotSession(Base):
    __tablename__ = "copilot_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="New Conversation")
    context_type: Mapped[str] = mapped_column(String(50), nullable=True)  # incident | alert | asset | None
    context_id: Mapped[str] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    messages: Mapped[list["CopilotMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="CopilotMessage.created_at"
    )


class CopilotMessage(Base):
    __tablename__ = "copilot_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(String(36), ForeignKey("copilot_sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant | system
    content: Mapped[str] = mapped_column(Text, nullable=False)
    action_proposal: Mapped[dict] = mapped_column(JSON, nullable=True)
    referenced_entities: Mapped[dict] = mapped_column(JSON, nullable=True)  # alerts/incidents cited
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    session: Mapped["CopilotSession"] = relationship(back_populates="messages")


class ActionProposal(Base):
    """A copilot-drafted action proposal, pending human approval via Agent Orchestrator."""
    __tablename__ = "copilot_action_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(String(36), ForeignKey("copilot_sessions.id"), index=True)
    message_id: Mapped[str] = mapped_column(String(36), nullable=True)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target: Mapped[str] = mapped_column(String(200), nullable=False)  # asset_id, ip, process name etc.
    reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(20), nullable=False, default="medium")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="proposed")  # proposed|approved|rejected|executed
    orchestrator_task_id: Mapped[str] = mapped_column(String(100), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
