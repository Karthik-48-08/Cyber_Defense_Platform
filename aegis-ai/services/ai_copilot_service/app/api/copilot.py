import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.schemas import (
    ChatRequest, ChatResponse, ChatMessageOut,
    SessionCreate, SessionOut, SessionDetailOut, ActionProposalOut,
)
from app.services.context_retriever import ContextRetriever
from app.services.reasoning_engine import CopilotReasoningEngine
from app.services.conversation_manager import ConversationManager
from app.services.action_proposal_builder import ActionProposalBuilder

router = APIRouter()
logger = logging.getLogger(__name__)

_context_retriever = ContextRetriever()
_reasoning_engine = CopilotReasoningEngine()
_conversation_manager = ConversationManager()
_proposal_builder = ActionProposalBuilder()


@router.post("/sessions", response_model=SessionOut)
async def create_session(payload: SessionCreate, db: AsyncSession = Depends(get_db)):
    session = await _conversation_manager.create_session(
        db, context_type=payload.context_type, context_id=payload.context_id, title=payload.title
    )
    return SessionOut(
        id=session.id,
        title=session.title,
        context_type=session.context_type,
        context_id=session.context_id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        message_count=0,
    )


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(limit: int = Query(50, ge=1, le=200), db: AsyncSession = Depends(get_db)):
    sessions = await _conversation_manager.list_sessions(db, limit=limit)
    out = []
    for s in sessions:
        count = await _conversation_manager.get_message_count(db, s.id)
        out.append(SessionOut(
            id=s.id, title=s.title, context_type=s.context_type, context_id=s.context_id,
            created_at=s.created_at, updated_at=s.updated_at, message_count=count,
        ))
    return out


@router.get("/sessions/{session_id}", response_model=SessionDetailOut)
async def get_session(session_id: str, db: AsyncSession = Depends(get_db)):
    session = await _conversation_manager.get_session_with_messages(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return SessionDetailOut(
        id=session.id, title=session.title, context_type=session.context_type,
        context_id=session.context_id, created_at=session.created_at, updated_at=session.updated_at,
        message_count=len(session.messages),
        messages=[ChatMessageOut.model_validate(m) for m in session.messages],
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, db: AsyncSession = Depends(get_db)):
    # Get or create session
    if payload.session_id:
        session = await _conversation_manager.get_session(db, payload.session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        session_id = session.id
        context_type = payload.context_type or session.context_type
        context_id = payload.context_id or session.context_id
    else:
        session = await _conversation_manager.create_session(
            db, context_type=payload.context_type, context_id=payload.context_id
        )
        session_id = session.id
        context_type = payload.context_type
        context_id = payload.context_id

    # Persist user message
    await _conversation_manager.add_message(db, session_id, "user", payload.message)

    # Retrieve context
    context = await _retrieve_context(context_type, context_id, payload.message)

    # Get conversation history
    history = await _conversation_manager.get_recent_history(db, session_id)

    # Generate response
    answer, proposal_data, llm_used = await _reasoning_engine.generate_response(
        payload.message, context, history
    )

    # Persist assistant message
    assistant_msg = await _conversation_manager.add_message(
        db, session_id, "assistant", answer,
        action_proposal=proposal_data,
        referenced_entities=_summarize_entities(context),
    )

    # Create action proposal record if present
    proposal_out = None
    if proposal_data:
        try:
            proposal = await _proposal_builder.create_proposal(
                db, session_id, assistant_msg.id,
                action_type=proposal_data.get("action_type", "escalate_to_analyst"),
                target=proposal_data.get("target", "unknown"),
                reasoning=proposal_data.get("reasoning", ""),
                risk_level=proposal_data.get("risk_level", "medium"),
            )
            proposal_out = ActionProposalOut.model_validate(proposal)
        except Exception as e:
            logger.warning(f"Failed to create action proposal: {e}")

    return ChatResponse(
        session_id=session_id,
        message=ChatMessageOut.model_validate(assistant_msg),
        action_proposal=proposal_out,
        llm_used=llm_used,
    )


async def _retrieve_context(context_type: str | None, context_id: str | None, message: str) -> dict:
    if context_type == "incident" and context_id:
        return await _context_retriever.get_incident_context(context_id)
    if context_type == "alert" and context_id:
        return await _context_retriever.get_alert_context(context_id)
    if context_type == "asset" and context_id:
        return await _context_retriever.get_asset_context(context_id)
    return await _context_retriever.get_general_context(message)


def _summarize_entities(context: dict) -> dict:
    """Lightweight record of what entities were referenced, for audit/UI display."""
    summary = {"type": context.get("type", "general")}
    if context.get("id"):
        summary["id"] = context["id"]
    if context.get("mentioned_asset"):
        summary["mentioned_asset"] = context["mentioned_asset"]
    return summary
