"""
ConversationManager — creates/retrieves copilot chat sessions and messages.
"""
import logging

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.db_models import CopilotSession, CopilotMessage

logger = logging.getLogger(__name__)


class ConversationManager:
    async def create_session(
        self,
        db: AsyncSession,
        context_type: str | None = None,
        context_id: str | None = None,
        title: str | None = None,
    ) -> CopilotSession:
        if not title:
            if context_type and context_id:
                title = f"{context_type.capitalize()}: {context_id}"
            else:
                title = "New Conversation"

        session = CopilotSession(
            title=title,
            context_type=context_type,
            context_id=context_id,
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)
        return session

    async def get_session(self, db: AsyncSession, session_id: str) -> CopilotSession | None:
        result = await db.execute(
            select(CopilotSession).where(CopilotSession.id == session_id)
        )
        return result.scalar_one_or_none()

    async def get_session_with_messages(self, db: AsyncSession, session_id: str) -> CopilotSession | None:
        from sqlalchemy.orm import selectinload
        result = await db.execute(
            select(CopilotSession)
            .options(selectinload(CopilotSession.messages))
            .where(CopilotSession.id == session_id)
        )
        return result.scalar_one_or_none()

    async def list_sessions(self, db: AsyncSession, limit: int = 50) -> list[CopilotSession]:
        result = await db.execute(
            select(CopilotSession).order_by(CopilotSession.updated_at.desc()).limit(limit)
        )
        return list(result.scalars().all())

    async def get_message_count(self, db: AsyncSession, session_id: str) -> int:
        result = await db.execute(
            select(func.count()).select_from(CopilotMessage).where(CopilotMessage.session_id == session_id)
        )
        return result.scalar() or 0

    async def get_recent_history(self, db: AsyncSession, session_id: str) -> list[dict]:
        result = await db.execute(
            select(CopilotMessage)
            .where(CopilotMessage.session_id == session_id)
            .order_by(CopilotMessage.created_at.desc())
            .limit(settings.MAX_HISTORY_MESSAGES)
        )
        messages = list(result.scalars().all())
        messages.reverse()
        return [{"role": m.role, "content": m.content} for m in messages]

    async def add_message(
        self,
        db: AsyncSession,
        session_id: str,
        role: str,
        content: str,
        action_proposal: dict | None = None,
        referenced_entities: dict | None = None,
    ) -> CopilotMessage:
        message = CopilotMessage(
            session_id=session_id,
            role=role,
            content=content,
            action_proposal=action_proposal,
            referenced_entities=referenced_entities,
        )
        db.add(message)

        # Touch session updated_at
        session = await self.get_session(db, session_id)
        if session:
            from datetime import datetime, timezone
            session.updated_at = datetime.now(timezone.utc)

        await db.commit()
        await db.refresh(message)
        return message
