import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest

from app.api.routes import MONITORED_APPLICATIONS
from app.api.simulations import StartRequest
from app.engines.correlator import AlertCorrelator, AlertRecord
from app.engines.sigma_engine import SigmaRuleEngine
from app.simulation.datasets import FEATURE_COLUMNS, archive, assemble, event_row
from app.simulation import engine as worker
from app.simulation.engine import deliver_events, finish_run, receipt_id, terminal_status
from app.simulation.fixtures import Scenario, make_plan
from app.simulation.receipts import claim_application_event, matches_plan
from pydantic import ValidationError


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("target", MONITORED_APPLICATIONS, ids=lambda target: target["application_id"])
@pytest.mark.parametrize("scenario", list(Scenario))
def test_fixtures_are_reproducible_and_expected_events_match_rules(target, scenario):
    run_id = uuid4()
    events, truth = make_plan(target, scenario, run_id, 271, NOW)
    again, _ = make_plan(target, scenario, uuid4(), 271, NOW)
    comparable = lambda rows: [{k: v for k, v in event.items() if k not in {"occurrence_id", "simulation_run_id"}} for event in rows]
    assert comparable(events) == comparable(again)
    assert len({event["occurrence_id"] for event in events}) == 4
    sigma = SigmaRuleEngine("sigma_rules")
    sigma.load_rules()
    hits = []
    for event in events:
        assert not {"expected_class", "expected_incident_group", "scenario", "seed"} & event.keys()
        assert event["application_id"] == target["application_id"]
        sample = {**event, "asset_id": target["asset_id"], "log_type": "application"}
        matched = sigma.match_event(sample)
        expected = truth[event["occurrence_id"]]
        assert bool(matched) == (expected["expected_class"] != "normal")
        assert expected["expected_incident_group"] == (str(run_id) if matched else None)
        hits.extend(matched)
    assert len(hits) == (0 if scenario == Scenario.NORMAL else 2)


def test_request_rejects_unregistered_targets_arbitrary_payloads_and_unknown_scenarios():
    valid = {"application_id": "aegis-demo-store", "scenario": "normal_activity"}
    for overrides in ({"application_id": "unregistered"}, {"scenario": "custom"}, {"target_url": "http://example.invalid"},
                      {"payload": {"arbitrary": "field"}}, {"seed": -1}, {"seed": True}):
        with pytest.raises(ValidationError):
            StartRequest.model_validate({**valid, **overrides})


@pytest.mark.asyncio
async def test_delivery_retries_identical_occurrences_and_records_only_positive_receipts():
    rows = [{"occurrence_id": "one", "timestamp": "original"}, {"occurrence_id": "two", "timestamp": "original"}]
    transmit = AsyncMock(side_effect=[httpx.ConnectError("fixture"), "accepted-one", ValueError("no receipt"), ValueError("no receipt")])
    record = AsyncMock()
    await deliver_events(rows, transmit, record, retry_delay=0)
    assert [call.args[0] for call in transmit.await_args_list] == [rows[0], rows[0], rows[1], rows[1]]
    record.assert_awaited_once_with("one", "accepted-one")
    with pytest.raises(ValueError):
        receipt_id(httpx.Response(202, json={"accepted": 1, "failed": 0, "event_ids": "not a list"}))


@pytest.mark.asyncio
async def test_interrupted_delivery_stops_and_final_status_uses_durable_progress():
    send = AsyncMock(side_effect=asyncio.CancelledError)
    record = AsyncMock()
    with pytest.raises(asyncio.CancelledError):
        await deliver_events([{"occurrence_id": "one"}], send, record)
    record.assert_not_awaited()
    for acknowledged, processed, expected in ((0, 0, "failed"), (1, 0, "partial"), (0, 1, "partial"), (0, 3, "completed")):
        run = SimpleNamespace(events=[{}, {}, {}], acknowledgments=dict.fromkeys(range(acknowledged)))
        finish_run(run, processed, "Interrupted")
        assert run.status == terminal_status(3, acknowledged, processed) == expected
        assert run.error == (None if expected == "completed" else "Interrupted")
        assert run.finished_at.tzinfo is not None


@pytest.mark.asyncio
async def test_startup_reconciles_queued_and_interrupted_runs_without_resending(monkeypatch):
    first = SimpleNamespace(id=uuid4(), status="queued", events=[{}, {}], acknowledgments={})
    second = SimpleNamespace(id=uuid4(), status="running", events=[{}, {}], acknowledgments={"fixture": "accepted"})
    session = AsyncMock()
    response = MagicMock()
    response.scalars.return_value.all.return_value = [first, second]
    session.execute.return_value = response

    @asynccontextmanager
    async def persisted_session():
        yield session

    monkeypatch.setattr(worker, "get_db_context", persisted_session)
    monkeypatch.setattr(worker, "lab_enabled", lambda: True)
    monkeypatch.setattr(worker, "processed_count", AsyncMock(side_effect=[0, 1]))
    engine = worker.SimulationEngine()
    await engine.recover()
    assert (first.status, second.status) == ("failed", "partial")
    assert all(run.error == "Interrupted by detection service restart" and run.finished_at for run in [first, second])
    assert not engine.jobs


def test_lab_requires_explicit_opt_in_and_a_local_collector(monkeypatch):
    monkeypatch.setattr(worker.settings, "simulation_lab_enabled", False)
    monkeypatch.setattr(worker.settings, "llm_enabled", False)
    monkeypatch.setattr(worker.settings, "simulation_collector_url", "http://127.0.0.1:18002")
    assert not worker.lab_enabled()
    monkeypatch.setattr(worker.settings, "simulation_lab_enabled", True)
    assert worker.lab_endpoint() == "http://127.0.0.1:18002/api/v1/telemetry/events"
    monkeypatch.setattr(worker.settings, "simulation_collector_url", "http://127.0.0.1.example.invalid:18002")
    with pytest.raises(RuntimeError):
        worker.lab_endpoint()


@pytest.mark.asyncio
async def test_kafka_receipt_requires_the_run_plan_and_rejects_duplicate_claims():
    target = MONITORED_APPLICATIONS[0]
    run_id = uuid4()
    events, _ = make_plan(target, Scenario.TRAFFIC, run_id, 2, NOW)
    sample = {**events[1], "source_type": "application", "asset_id": target["asset_id"], "event_id": "collector-id"}
    assert matches_plan(sample, events[1])
    db = AsyncMock()
    db.get.return_value = SimpleNamespace(application_id=target["application_id"], asset_id=target["asset_id"], events=events)
    first, duplicate = MagicMock(), MagicMock()
    first.scalar_one_or_none.return_value = sample["occurrence_id"]
    duplicate.scalar_one_or_none.return_value = None
    db.execute.side_effect = [first, duplicate]
    assert not await claim_application_event(db, {**sample, "operation": "unplanned"})
    db.execute.assert_not_called()
    assert await claim_application_event(db, sample)
    assert not await claim_application_event(db, sample)


@pytest.mark.asyncio
async def test_runs_do_not_correlate_with_live_or_other_run_alerts():
    correlator = AlertCorrelator()
    first_run, second_run = str(uuid4()), str(uuid4())

    def alert(run=None):
        return AlertRecord(str(uuid4()), "rule", "one-asset", "medium", None, .8,
                           {"simulation_run_id": run} if run else {}, None, "application", NOW)

    assert not await correlator.ingest_alert(alert())
    assert not await correlator.ingest_alert(alert(first_run))
    assert not await correlator.ingest_alert(alert(second_run))
    results = await correlator.ingest_alert(alert(first_run))
    assert len(results) == 1 and results[0].correlation_key == f"simulation:{first_run}:asset:one-asset"
    assert results[0].alert_count == 2


def test_dataset_separates_labels_filters_metadata_and_preserves_distinct_occurrences():
    target = MONITORED_APPLICATIONS[0]
    events, truth = make_plan(target, Scenario.DATA, uuid4(), 2, NOW)
    records = []
    for n, event in enumerate(events):
        row = event_row({**event, "scenario": "private", "seed": "private", "features": {**event.get("features", {}), "label": "private"}}, str(n), target["asset_id"])
        records.append((row, truth[event["occurrence_id"]]))
    data, labels, duplicates = assemble([*records, records[0]])
    assert len(data) == len(labels) == 4
    assert duplicates == 1
    assert len({label["split_group"] for label in labels}) == 1
    assert all(set(row["features"]) == set(FEATURE_COLUMNS) for row in data)
    assert all(not {"seed", "scenario", "expected_class", "split_group"} & row.keys() for row in data)
    dataset = SimpleNamespace(manifest={"version": "test"}, events=data, truth=labels)
    for fmt in ("jsonl", "csv"):
        packed = archive(dataset, fmt)
        assert packed == archive(dataset, fmt)
        with ZipFile(BytesIO(packed)) as bundle:
            assert set(bundle.namelist()) == {f"events.{fmt}", f"labels.{fmt}", "manifest.json", "schema.json"}
            assert b"expected_class" not in bundle.read(f"events.{fmt}")
            assert b"expected_class" in bundle.read(f"labels.{fmt}")
            assert "features" in json.loads(bundle.read("schema.json"))
