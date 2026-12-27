"""
Milestone 8 Unit Tests — AI Copilot Service
All external dependencies (PostgreSQL, Ollama, HTTP) are mocked.
Run with: pytest tests/test_milestone8.py -v
"""
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ─── Fixtures / helpers ─────────────────────────────────────────────────────────

def make_alert(i: int = 1, **overrides) -> dict:
    base = {
        "alert_id": f"alert-{i:04d}",
        "rule_id": f"sigma-rule-{i}",
        "asset_id": f"asset-{i:03d}",
        "severity": "high",
        "mitre_technique": "T1059.001",
        "confidence_score": 0.85,
        "status": "open",
        "created_at": "2024-01-15T10:00:00+00:00",
    }
    base.update(overrides)
    return base


def make_incident(i: int = 1, **overrides) -> dict:
    base = {
        "incident_id": f"inc-{i:04d}",
        "title": f"Incident {i}",
        "severity": "high",
        "status": "open",
        "mitre_techniques": ["T1021", "T1078"],
        "affected_assets": [f"asset-{i:03d}"],
        "alert_count": 3,
        "created_at": "2024-01-15T09:00:00+00:00",
    }
    base.update(overrides)
    return base


def make_prediction(i: int = 1) -> dict:
    return {
        "prediction_id": f"pred-{i:04d}",
        "threat_type": "brute_force_imminent",
        "confidence": 0.85,
        "status": "active",
    }


def make_task(i: int = 1, status: str = "pending_approval") -> dict:
    return {
        "id": f"task-{i:04d}",
        "incident_id": f"inc-{i:04d}",
        "status": status,
        "selected_playbook": "generic_investigation",
    }


# ─── Schema tests ───────────────────────────────────────────────────────────────

class TestSchemas:
    def test_chat_request_minimal(self):
        from app.models.schemas import ChatRequest
        req = ChatRequest(message="What's the SOC status?")
        assert req.session_id is None
        assert req.context_type is None

    def test_chat_request_with_context(self):
        from app.models.schemas import ChatRequest
        req = ChatRequest(
            message="Explain this incident",
            context_type="incident",
            context_id="inc-0001",
        )
        assert req.context_type == "incident"
        assert req.context_id == "inc-0001"

    def test_action_proposal_create_valid_types(self):
        from app.models.schemas import ActionProposalCreate
        prop = ActionProposalCreate(
            action_type="isolate_host",
            target="asset-001",
            reasoning="Lateral movement detected",
            risk_level="high",
        )
        assert prop.action_type == "isolate_host"
        assert prop.risk_level == "high"

    def test_action_proposal_invalid_type_rejected(self):
        from app.models.schemas import ActionProposalCreate
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            ActionProposalCreate(
                action_type="nuke_everything",  # not a valid action type
                target="asset-001",
                reasoning="bad",
            )

    def test_chat_response_schema(self):
        from app.models.schemas import ChatResponse, ChatMessageOut
        now = datetime.now(timezone.utc)
        resp = ChatResponse(
            session_id="sess-1",
            message=ChatMessageOut(
                id="msg-1", session_id="sess-1", role="assistant",
                content="Hello", action_proposal=None, referenced_entities=None,
                created_at=now,
            ),
            llm_used=False,
        )
        assert resp.session_id == "sess-1"
        assert resp.action_proposal is None
        assert resp.llm_used is False

    def test_session_create_defaults(self):
        from app.models.schemas import SessionCreate
        s = SessionCreate()
        assert s.context_type is None
        assert s.title is None


# ─── Config tests ───────────────────────────────────────────────────────────────

class TestConfig:
    def test_defaults(self):
        from app.core.config import settings
        assert settings.LLM_ENABLED is False
        assert settings.OLLAMA_MODEL == "llama3.2"
        assert settings.MAX_HISTORY_MESSAGES == 20

    def test_downstream_urls(self):
        from app.core.config import settings
        assert "8004" in settings.DETECTION_ENGINE_URL
        assert "8005" in settings.AGENT_ORCHESTRATOR_URL
        assert "8006" in settings.THREAT_DEFENSE_URL
        assert "8007" in settings.TIMELINE_GRAPH_URL


# ─── ContextRetriever tests ─────────────────────────────────────────────────────

class TestContextRetriever:
    def _make_retriever(self):
        from app.services.context_retriever import ContextRetriever
        r = ContextRetriever()
        r._http = AsyncMock()
        return r

    @pytest.mark.asyncio
    async def test_get_incident_context_found(self):
        retriever = self._make_retriever()

        inc_resp = MagicMock()
        inc_resp.status_code = 200
        inc_resp.json.return_value = [make_incident(1)]

        alert_resp = MagicMock()
        alert_resp.status_code = 200
        alert_resp.json.return_value = [make_alert(1)]

        retriever._http.get = AsyncMock(side_effect=[inc_resp, alert_resp])

        ctx = await retriever.get_incident_context("inc-0001")
        assert ctx["type"] == "incident"
        assert ctx["incident"]["incident_id"] == "inc-0001"

    @pytest.mark.asyncio
    async def test_get_incident_context_not_found(self):
        retriever = self._make_retriever()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = []
        retriever._http.get = AsyncMock(return_value=resp)

        ctx = await retriever.get_incident_context("inc-9999")
        assert ctx.get("incident") is None

    @pytest.mark.asyncio
    async def test_get_incident_context_http_failure_graceful(self):
        retriever = self._make_retriever()
        retriever._http.get = AsyncMock(side_effect=Exception("Connection refused"))
        ctx = await retriever.get_incident_context("inc-0001")
        assert ctx["type"] == "incident"
        assert "incident" not in ctx or ctx.get("incident") is None

    @pytest.mark.asyncio
    async def test_get_alert_context_found(self):
        retriever = self._make_retriever()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = [make_alert(1)]
        retriever._http.get = AsyncMock(return_value=resp)

        ctx = await retriever.get_alert_context("alert-0001")
        assert ctx["alert"]["alert_id"] == "alert-0001"

    @pytest.mark.asyncio
    async def test_get_asset_context(self):
        retriever = self._make_retriever()
        graph_resp = MagicMock()
        graph_resp.status_code = 200
        graph_resp.json.return_value = {"nodes": [], "edges": []}

        alert_resp = MagicMock()
        alert_resp.status_code = 200
        alert_resp.json.return_value = [make_alert(1, asset_id="asset-001")]

        retriever._http.get = AsyncMock(side_effect=[graph_resp, alert_resp])

        ctx = await retriever.get_asset_context("asset-001")
        assert ctx["type"] == "asset"
        assert len(ctx["alerts"]) == 1

    @pytest.mark.asyncio
    async def test_get_general_context(self):
        retriever = self._make_retriever()
        with patch.object(retriever, "_fetch_alerts", new=AsyncMock(return_value=[make_alert(1), make_alert(2, status="closed")])), \
             patch.object(retriever, "_fetch_incidents", new=AsyncMock(return_value=[make_incident(1)])), \
             patch.object(retriever, "_fetch_predictions", new=AsyncMock(return_value=[make_prediction(1)])), \
             patch.object(retriever, "_fetch_tasks", new=AsyncMock(return_value=[make_task(1)])):
            ctx = await retriever.get_general_context("what's the status?")
            assert ctx["type"] == "general"
            assert ctx["open_alerts_count"] == 1  # only one has status "open"
            assert len(ctx["pending_tasks"]) == 1

    @pytest.mark.asyncio
    async def test_get_general_context_detects_asset_mention(self):
        retriever = self._make_retriever()
        with patch.object(retriever, "_fetch_alerts", new=AsyncMock(return_value=[make_alert(1, asset_id="host-007")])), \
             patch.object(retriever, "_fetch_incidents", new=AsyncMock(return_value=[])), \
             patch.object(retriever, "_fetch_predictions", new=AsyncMock(return_value=[])), \
             patch.object(retriever, "_fetch_tasks", new=AsyncMock(return_value=[])):
            ctx = await retriever.get_general_context("what happened on host-007?")
            assert ctx.get("mentioned_asset") == "host-007"
            assert len(ctx["mentioned_asset_alerts"]) == 1

    @pytest.mark.asyncio
    async def test_fetch_alerts_failure_returns_empty(self):
        retriever = self._make_retriever()
        retriever._http.get = AsyncMock(side_effect=Exception("down"))
        result = await retriever._fetch_alerts()
        assert result == []

    @pytest.mark.asyncio
    async def test_fetch_alerts_non_200_returns_empty(self):
        retriever = self._make_retriever()
        resp = MagicMock()
        resp.status_code = 503
        retriever._http.get = AsyncMock(return_value=resp)
        result = await retriever._fetch_alerts()
        assert result == []


# ─── ReasoningEngine tests ──────────────────────────────────────────────────────

class TestReasoningEngine:
    def _make_engine(self):
        from app.services.reasoning_engine import CopilotReasoningEngine
        engine = CopilotReasoningEngine()
        engine._http = AsyncMock()
        return engine

    @pytest.mark.asyncio
    async def test_llm_disabled_uses_heuristic(self):
        engine = self._make_engine()
        with patch("app.services.reasoning_engine.settings") as mock_settings:
            mock_settings.LLM_ENABLED = False
            answer, proposal, llm_used = await engine.generate_response(
                "what's the status?", {"type": "general", "open_alerts_count": 5, "open_incidents_count": 2}, []
            )
            assert llm_used is False
            assert "5" in answer or "open" in answer.lower()

    @pytest.mark.asyncio
    async def test_llm_enabled_success(self):
        engine = self._make_engine()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "response": json.dumps({
                "answer": "This looks like a brute force attack.",
                "action_proposal": {
                    "action_type": "force_password_reset",
                    "target": "asset-001",
                    "reasoning": "High confidence brute force",
                    "risk_level": "medium",
                },
            })
        }
        engine._http.post = AsyncMock(return_value=mock_resp)

        with patch("app.services.reasoning_engine.settings") as mock_settings:
            mock_settings.LLM_ENABLED = True
            mock_settings.OLLAMA_BASE_URL = "http://localhost:11434"
            mock_settings.OLLAMA_MODEL = "llama3.2"
            answer, proposal, llm_used = await engine.generate_response(
                "what happened?", {"type": "alert"}, []
            )
            assert llm_used is True
            assert "brute force" in answer.lower()
            assert proposal["action_type"] == "force_password_reset"

    @pytest.mark.asyncio
    async def test_llm_failure_falls_back(self):
        engine = self._make_engine()
        engine._http.post = AsyncMock(side_effect=Exception("Ollama down"))

        with patch("app.services.reasoning_engine.settings") as mock_settings:
            mock_settings.LLM_ENABLED = True
            mock_settings.OLLAMA_BASE_URL = "http://localhost:11434"
            mock_settings.OLLAMA_MODEL = "llama3.2"
            mock_settings.LLM_TIMEOUT_SECONDS = 30
            answer, proposal, llm_used = await engine.generate_response(
                "status?", {"type": "general", "open_alerts_count": 0, "open_incidents_count": 0}, []
            )
            assert llm_used is False
            assert answer  # heuristic still produces something

    @pytest.mark.asyncio
    async def test_llm_bad_json_falls_back(self):
        engine = self._make_engine()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"response": "not valid json at all {{{"}
        engine._http.post = AsyncMock(return_value=mock_resp)

        with patch("app.services.reasoning_engine.settings") as mock_settings:
            mock_settings.LLM_ENABLED = True
            mock_settings.OLLAMA_BASE_URL = "http://localhost:11434"
            mock_settings.OLLAMA_MODEL = "llama3.2"
            answer, proposal, llm_used = await engine.generate_response(
                "status?", {"type": "general", "open_alerts_count": 1, "open_incidents_count": 0}, []
            )
            assert llm_used is False

    @pytest.mark.asyncio
    async def test_llm_non_200_falls_back(self):
        engine = self._make_engine()
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        engine._http.post = AsyncMock(return_value=mock_resp)

        with patch("app.services.reasoning_engine.settings") as mock_settings:
            mock_settings.LLM_ENABLED = True
            mock_settings.OLLAMA_BASE_URL = "http://localhost:11434"
            mock_settings.OLLAMA_MODEL = "llama3.2"
            answer, proposal, llm_used = await engine.generate_response(
                "status?", {"type": "general", "open_alerts_count": 0, "open_incidents_count": 0}, []
            )
            assert llm_used is False

    def test_heuristic_incident_with_lateral_movement_proposes_isolation(self):
        engine = self._make_engine()
        context = {
            "type": "incident",
            "incident": make_incident(1, mitre_techniques=["T1021"], affected_assets=["asset-001"]),
            "related_alerts": [],
        }
        answer, proposal, llm_used = engine._heuristic_incident(context)
        assert proposal is not None
        assert proposal["action_type"] == "isolate_host"
        assert proposal["target"] == "asset-001"

    def test_heuristic_incident_no_lateral_movement_no_proposal(self):
        engine = self._make_engine()
        context = {
            "type": "incident",
            "incident": make_incident(1, mitre_techniques=["T1566"], affected_assets=["asset-001"]),
            "related_alerts": [],
        }
        answer, proposal, llm_used = engine._heuristic_incident(context)
        assert proposal is None

    def test_heuristic_incident_not_found(self):
        engine = self._make_engine()
        answer, proposal, llm_used = engine._heuristic_incident({"type": "incident", "id": "inc-9999"})
        assert "couldn't find" in answer.lower()
        assert proposal is None

    def test_heuristic_alert_high_confidence_brute_force_proposes_reset(self):
        engine = self._make_engine()
        context = {
            "type": "alert",
            "alert": make_alert(1, mitre_technique="T1110.001", confidence_score=0.9),
        }
        answer, proposal, llm_used = engine._heuristic_alert(context)
        assert proposal is not None
        assert proposal["action_type"] == "force_password_reset"

    def test_heuristic_alert_low_confidence_no_proposal(self):
        engine = self._make_engine()
        context = {
            "type": "alert",
            "alert": make_alert(1, mitre_technique="T1110.001", confidence_score=0.3),
        }
        answer, proposal, llm_used = engine._heuristic_alert(context)
        assert proposal is None

    def test_heuristic_alert_not_found(self):
        engine = self._make_engine()
        answer, proposal, llm_used = engine._heuristic_alert({"type": "alert", "id": "alert-9999"})
        assert "couldn't find" in answer.lower()

    def test_heuristic_asset_with_alerts(self):
        engine = self._make_engine()
        context = {
            "type": "asset",
            "id": "asset-001",
            "alerts": [make_alert(1, severity="critical")],
        }
        answer, proposal, llm_used = engine._heuristic_asset(context)
        assert "asset-001" in answer
        assert "review" in answer.lower()

    def test_heuristic_general_status_query(self):
        engine = self._make_engine()
        context = {
            "type": "general",
            "open_alerts_count": 10,
            "open_incidents_count": 3,
            "active_predictions": [],
            "pending_tasks": [],
        }
        answer, proposal, llm_used = engine._heuristic_response("give me a status summary", context)
        assert "10" in answer
        assert "3" in answer

    def test_heuristic_general_prediction_query(self):
        engine = self._make_engine()
        context = {
            "type": "general",
            "open_alerts_count": 0,
            "open_incidents_count": 0,
            "active_predictions": [make_prediction(1)],
            "pending_tasks": [],
        }
        answer, proposal, llm_used = engine._heuristic_response("any threats predicted?", context)
        assert "brute_force_imminent" in answer or "prediction" in answer.lower()

    def test_parse_llm_output_strips_markdown_fences(self):
        engine = self._make_engine()
        raw = '```json\n{"answer": "test", "action_proposal": null}\n```'
        parsed = engine._parse_llm_output(raw)
        assert parsed["answer"] == "test"

    def test_parse_llm_output_invalid_returns_none(self):
        engine = self._make_engine()
        parsed = engine._parse_llm_output("definitely not json")
        assert parsed is None

    def test_trim_context_limits_lists(self):
        engine = self._make_engine()
        context = {"recent_alerts": [make_alert(i) for i in range(30)]}
        trimmed = engine._trim_context(context)
        assert len(trimmed["recent_alerts"]) == 10


# ─── ConversationManager tests ──────────────────────────────────────────────────

class TestConversationManager:
    @pytest.mark.asyncio
    async def test_create_session_default_title(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()
        mock_db.refresh = AsyncMock()

        session = await mgr.create_session(mock_db)
        assert session.title == "New Conversation"
        mock_db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_create_session_with_context_generates_title(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()
        mock_db.refresh = AsyncMock()

        session = await mgr.create_session(mock_db, context_type="incident", context_id="inc-0001")
        assert "Incident" in session.title
        assert "inc-0001" in session.title

    @pytest.mark.asyncio
    async def test_get_session_not_found(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await mgr.get_session(mock_db, "nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_recent_history_formats_correctly(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()

        mock_msg1 = MagicMock(role="user", content="Hello")
        mock_msg2 = MagicMock(role="assistant", content="Hi there")
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_msg2, mock_msg1]  # reverse order from DB
        mock_db.execute = AsyncMock(return_value=mock_result)

        history = await mgr.get_recent_history(mock_db, "sess-1")
        assert len(history) == 2
        assert history[0]["role"] == "user"  # should be reversed back to chronological
        assert history[1]["role"] == "assistant"

    @pytest.mark.asyncio
    async def test_add_message_persists_and_touches_session(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()
        mock_db.refresh = AsyncMock()

        mock_session = MagicMock()
        with patch.object(mgr, "get_session", new=AsyncMock(return_value=mock_session)):
            msg = await mgr.add_message(mock_db, "sess-1", "user", "test message")
            assert msg.role == "user"
            assert msg.content == "test message"
            mock_db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_message_count(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar.return_value = 5
        mock_db.execute = AsyncMock(return_value=mock_result)

        count = await mgr.get_message_count(mock_db, "sess-1")
        assert count == 5

    @pytest.mark.asyncio
    async def test_list_sessions_empty(self):
        from app.services.conversation_manager import ConversationManager
        mgr = ConversationManager()
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        sessions = await mgr.list_sessions(mock_db)
        assert sessions == []


# ─── ActionProposalBuilder tests ────────────────────────────────────────────────

class TestActionProposalBuilder:
    def _make_builder(self):
        from app.services.action_proposal_builder import ActionProposalBuilder
        builder = ActionProposalBuilder()
        builder._http = AsyncMock()
        return builder

    @pytest.mark.asyncio
    async def test_create_proposal_persists(self):
        builder = self._make_builder()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()
        mock_db.refresh = AsyncMock()

        with patch.object(builder, "_register_with_orchestrator", new=AsyncMock()):
            proposal = await builder.create_proposal(
                mock_db, "sess-1", "msg-1",
                action_type="isolate_host",
                target="asset-001",
                reasoning="Lateral movement detected",
                risk_level="high",
            )
            assert proposal.action_type == "isolate_host"
            assert proposal.status == "proposed"
            mock_db.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_create_proposal_orchestrator_failure_does_not_block(self):
        builder = self._make_builder()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()
        mock_db.refresh = AsyncMock()

        with patch.object(builder, "_register_with_orchestrator", new=AsyncMock(side_effect=Exception("down"))):
            # Should not raise even though orchestrator call fails
            proposal = await builder.create_proposal(
                mock_db, "sess-1", "msg-1",
                action_type="block_ip",
                target="1.2.3.4",
                reasoning="C2 beacon detected",
            )
            assert proposal.action_type == "block_ip"

    @pytest.mark.asyncio
    async def test_register_with_orchestrator_success(self):
        builder = self._make_builder()
        mock_resp = MagicMock()
        mock_resp.status_code = 201
        mock_resp.json.return_value = {"id": "task-9999"}
        builder._http.post = AsyncMock(return_value=mock_resp)

        from app.models.db_models import ActionProposal
        proposal = ActionProposal(
            id="prop-1", session_id="sess-1", action_type="isolate_host",
            target="asset-001", reasoning="test", risk_level="high",
        )
        await builder._register_with_orchestrator(proposal)
        assert proposal.orchestrator_task_id == "task-9999"

    @pytest.mark.asyncio
    async def test_register_with_orchestrator_failure_graceful(self):
        builder = self._make_builder()
        builder._http.post = AsyncMock(side_effect=Exception("Connection refused"))

        from app.models.db_models import ActionProposal
        proposal = ActionProposal(
            id="prop-1", session_id="sess-1", action_type="isolate_host",
            target="asset-001", reasoning="test", risk_level="high",
        )
        # Should not raise
        await builder._register_with_orchestrator(proposal)
        assert proposal.orchestrator_task_id is None

    @pytest.mark.asyncio
    async def test_register_with_orchestrator_endpoint_missing_graceful(self):
        builder = self._make_builder()
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        builder._http.post = AsyncMock(return_value=mock_resp)

        from app.models.db_models import ActionProposal
        proposal = ActionProposal(
            id="prop-1", session_id="sess-1", action_type="isolate_host",
            target="asset-001", reasoning="test", risk_level="high",
        )
        await builder._register_with_orchestrator(proposal)
        assert proposal.orchestrator_task_id is None


# ─── Model tests ────────────────────────────────────────────────────────────────

class TestDbModels:
    def test_copilot_session_columns(self):
        from app.models.db_models import CopilotSession
        cols = {c.name for c in CopilotSession.__table__.columns}
        assert {"id", "title", "context_type", "context_id", "created_at", "updated_at"}.issubset(cols)

    def test_copilot_message_columns(self):
        from app.models.db_models import CopilotMessage
        cols = {c.name for c in CopilotMessage.__table__.columns}
        assert {"id", "session_id", "role", "content", "action_proposal", "created_at"}.issubset(cols)

    def test_action_proposal_columns(self):
        from app.models.db_models import ActionProposal
        cols = {c.name for c in ActionProposal.__table__.columns}
        assert {"id", "session_id", "action_type", "target", "reasoning", "risk_level", "status"}.issubset(cols)

    def test_no_metadata_column_anywhere(self):
        """AEGIS constraint: never use 'metadata' as a column name."""
        from app.models.db_models import CopilotSession, CopilotMessage, ActionProposal
        for model in (CopilotSession, CopilotMessage, ActionProposal):
            cols = {c.name for c in model.__table__.columns}
            assert "metadata" not in cols

    def test_json_columns_use_extra_data_or_specific_names(self):
        from app.models.db_models import CopilotMessage, ActionProposal
        from sqlalchemy import JSON
        msg_json_cols = {c.name for c in CopilotMessage.__table__.columns if isinstance(c.type, JSON)}
        assert "action_proposal" in msg_json_cols
        assert "referenced_entities" in msg_json_cols

        proposal_json_cols = {c.name for c in ActionProposal.__table__.columns if isinstance(c.type, JSON)}
        assert "extra_data" in proposal_json_cols


# ─── API router tests ───────────────────────────────────────────────────────────

class TestCopilotAPI:
    def test_router_has_expected_routes(self):
        from app.api.copilot import router
        paths = [r.path for r in router.routes if hasattr(r, "path")]
        assert "/sessions" in paths
        assert "/sessions/{session_id}" in paths
        assert "/chat" in paths

    def test_summarize_entities_general(self):
        from app.api.copilot import _summarize_entities
        result = _summarize_entities({"type": "general"})
        assert result["type"] == "general"

    def test_summarize_entities_with_id(self):
        from app.api.copilot import _summarize_entities
        result = _summarize_entities({"type": "incident", "id": "inc-0001"})
        assert result["id"] == "inc-0001"

    def test_summarize_entities_with_mentioned_asset(self):
        from app.api.copilot import _summarize_entities
        result = _summarize_entities({"type": "general", "mentioned_asset": "host-007"})
        assert result["mentioned_asset"] == "host-007"

    @pytest.mark.asyncio
    async def test_retrieve_context_routes_to_incident(self):
        from app.api.copilot import _retrieve_context
        with patch("app.api.copilot._context_retriever") as mock_retriever:
            mock_retriever.get_incident_context = AsyncMock(return_value={"type": "incident"})
            ctx = await _retrieve_context("incident", "inc-0001", "test message")
            mock_retriever.get_incident_context.assert_called_once_with("inc-0001")
            assert ctx["type"] == "incident"

    @pytest.mark.asyncio
    async def test_retrieve_context_routes_to_alert(self):
        from app.api.copilot import _retrieve_context
        with patch("app.api.copilot._context_retriever") as mock_retriever:
            mock_retriever.get_alert_context = AsyncMock(return_value={"type": "alert"})
            ctx = await _retrieve_context("alert", "alert-0001", "test message")
            mock_retriever.get_alert_context.assert_called_once_with("alert-0001")

    @pytest.mark.asyncio
    async def test_retrieve_context_falls_back_to_general(self):
        from app.api.copilot import _retrieve_context
        with patch("app.api.copilot._context_retriever") as mock_retriever:
            mock_retriever.get_general_context = AsyncMock(return_value={"type": "general"})
            ctx = await _retrieve_context(None, None, "what's happening?")
            mock_retriever.get_general_context.assert_called_once_with("what's happening?")


# ─── Edge cases ─────────────────────────────────────────────────────────────────

class TestEdgeCases:
    def test_action_types_match_agent_orchestrator_m4(self):
        """The 8 action types must match exactly what M4's Action Executor supports."""
        from app.models.schemas import ActionType
        import typing
        valid_types = typing.get_args(ActionType)
        expected = {
            "block_ip", "isolate_host", "kill_process", "collect_logs",
            "notify_soc", "force_password_reset", "escalate_to_analyst", "enrich_asset",
        }
        assert set(valid_types) == expected

    def test_risk_levels_valid(self):
        from app.models.schemas import RiskLevel
        import typing
        valid = typing.get_args(RiskLevel)
        assert set(valid) == {"low", "medium", "high", "critical"}

    @pytest.mark.asyncio
    async def test_reasoning_engine_never_proposes_when_context_empty(self):
        from app.services.reasoning_engine import CopilotReasoningEngine
        engine = CopilotReasoningEngine()
        engine._http = AsyncMock()
        answer, proposal, llm_used = engine._heuristic_response("hello", {"type": "general"})
        # Should not crash on missing keys, defaults to 0
        assert proposal is None

    def test_heuristic_asset_no_alerts(self):
        from app.services.reasoning_engine import CopilotReasoningEngine
        engine = CopilotReasoningEngine()
        engine._http = AsyncMock()
        answer, proposal, llm_used = engine._heuristic_asset({"type": "asset", "id": "asset-999", "alerts": []})
        assert "0 associated alert" in answer
        assert proposal is None

    def test_system_prompt_mentions_no_direct_execution(self):
        from app.services.reasoning_engine import SYSTEM_PROMPT
        assert "NEVER execute" in SYSTEM_PROMPT or "never execute" in SYSTEM_PROMPT.lower()

    def test_system_prompt_lists_all_action_types(self):
        from app.services.reasoning_engine import SYSTEM_PROMPT
        for action in ["block_ip", "isolate_host", "kill_process", "collect_logs",
                       "notify_soc", "force_password_reset", "escalate_to_analyst", "enrich_asset"]:
            assert action in SYSTEM_PROMPT
