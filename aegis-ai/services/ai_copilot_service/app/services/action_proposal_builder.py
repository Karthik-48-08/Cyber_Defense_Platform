"""
ActionProposalBuilder — persists a copilot action proposal and creates a
corresponding pending-approval task in the Agent Orchestrator so it appears
in the existing M4 approval queue. The copilot itself NEVER executes actions.
"""
import logging

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.db_models import ActionProposal

logger = logging.getLogger(__name__)


class ActionProposalBuilder:
    def __init__(self):
        self._http = httpx.AsyncClient(timeout=8.0)

    async def close(self):
        await self._http.aclose()

    async def create_proposal(
        self,
        db: AsyncSession,
        session_id: str,
        message_id: str | None,
        action_type: str,
        target: str,
        reasoning: str,
        risk_level: str = "medium",
        extra_data: dict | None = None,
    ) -> ActionProposal:
        proposal = ActionProposal(
            session_id=session_id,
            message_id=message_id,
            action_type=action_type,
            target=target,
            reasoning=reasoning,
            risk_level=risk_level,
            status="proposed",
            extra_data=extra_data,
        )
        db.add(proposal)
        await db.commit()
        await db.refresh(proposal)

        # Best-effort: notify Agent Orchestrator so it can surface this as a
        # pending task. Failure here doesn't block the chat response.
        try:
            await self._register_with_orchestrator(proposal)
        except Exception as e:
            logger.debug(f"Could not register proposal with orchestrator: {e}")

        return proposal

    async def _register_with_orchestrator(self, proposal: ActionProposal):
        """Best-effort call to Agent Orchestrator to surface this proposal for approval."""
        try:
            resp = await self._http.post(
                f"{settings.AGENT_ORCHESTRATOR_URL}/api/v1/tasks/from-copilot",
                json={
                    "action_type": proposal.action_type,
                    "target": proposal.target,
                    "reasoning": proposal.reasoning,
                    "risk_level": proposal.risk_level,
                    "source": "ai-copilot",
                    "proposal_id": proposal.id,
                },
            )
            if resp.status_code in (200, 201):
                data = resp.json()
                proposal.orchestrator_task_id = data.get("id") or data.get("task_id")
        except Exception as e:
            # Endpoint may not exist yet on Agent Orchestrator — that's fine,
            # the proposal still exists in our own DB for the analyst to see.
            logger.debug(f"Orchestrator registration skipped: {e}")
