"""Regression coverage for offline evaluation and optional shadow scoring."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.ml import router
from app.config import settings
from app.kafka import TelemetryConsumer
from app.offline_ml import data, public_data, train
from app.offline_ml.shadow import ShadowModel


def application_event(**overrides):
    target = data.REGISTRY["aegis-demo-store"]
    return {
        "source_type": "application", "event_type": "application", "event_id": uuid4().hex,
        "occurrence_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(),
        "application_id": target["application_id"], "asset_id": target["asset_id"], "environment": target["environment"],
        "category": "catalog", "operation": "catalog_view", "outcome": "success", **overrides,
    }


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    output = tmp_path_factory.mktemp("evaluation")
    partitions = data.custom_records(seed=78, repetitions=18)
    report = train.run_training(partitions, output, "application", 78, {"dataset_version": data.VERSION},
                                sigma_path=Path("sigma_rules"))
    return output, report


def test_features_allow_only_sanitized_telemetry():
    features = data.application_features(application_event(expected_class="anomaly", user="fictional",
        operation="unknown-secret", outcome={"credential": "fictional"},
        features={"request_count": True, "record_count": 100001, "token": "fictional"}))
    assert features == dict.fromkeys((*data.CATEGORICAL, *data.NUMERIC))
    valid = data.application_features(application_event(features={"request_count": 0, "record_count": 9}))
    frame = data.feature_frame([features, valid])
    assert tuple(frame) == (*data.CATEGORICAL, *data.NUMERIC)
    assert frame.iloc[0].isna().all()
    assert frame.loc[1, "request_count"] == 0


def test_grouped_dedup_reproducibility_and_all_classes():
    first = data.custom_records(42, 20)
    assert first == data.custom_records(42, 20)
    retained = data.deduplicate(first)
    groups = {split: {item[2] for item in rows} for split, rows in retained.items()}
    fingerprints = {split: {data.digest(item[3]) for item in rows} for split, rows in retained.items()}
    for left, right in (("train", "validation"), ("train", "test"), ("validation", "test")):
        assert not groups[left] & groups[right] and not fingerprints[left] & fingerprints[right]
    for rows in retained.values():
        assert {row[1] for row in rows} == set(data.CLASSES)
        assert {row[0]["application_id"] for row in rows} == data.REGISTRY.keys()
        assert len({(data.digest(row[3]), row[1]) for row in rows}) == len(rows)
    train_operations = {item[3]["operation"] for item in retained["train"] if item[0].get("routine_control")}
    assert train_operations == set().union(*data.ROUTINE_OPERATIONS.values())


def test_preprocessor_uses_only_fit_rows_and_handles_unknowns():
    training = data.feature_frame([data.application_features(application_event(features={"request_count": 4})),
                                   data.application_features(application_event(features={"request_count": 8}))])
    testing = data.feature_frame([data.application_features(application_event(category="directory", operation="directory_view"))])
    prep = train.preprocessor(data.CATEGORICAL, data.NUMERIC)
    prep.fit(training)
    categories = prep.named_transformers_["categories"]["one_hot"].categories_
    counts = prep.named_transformers_["counts"]["median"].statistics_
    assert categories[1].tolist() == ["catalog_view"]
    assert list(counts) == [6, 0]
    assert prep.transform(testing).shape[1] == prep.transform(training).shape[1]


def test_evaluation_persistence_and_comparability(trained):
    output, report = trained
    assert json.loads((output / "application-evaluation.json").read_text()) == report
    assert set(report["artifacts"]) == {"random_forest", "isolation_forest", "logistic_regression"}
    assert set(report["results"]) == set(report["artifacts"]) | {"sigma"}
    for result in report["results"].values():
        assert sum(map(sum, result["confusion_matrix"])) == report["splits"]["test"]["rows"]
        assert set(result["by_source_class"]) == set(data.CLASSES)
        assert 0 <= result["false_positive_rate"] <= 1
        assert result["latency"]["p95_ms"] > 0
    dataset = output / "application-data" / report["dataset_sha256"][:12]
    features = json.loads((dataset / "test-features.jsonl").read_text().splitlines()[0])
    label = json.loads((dataset / "test-labels.jsonl").read_text().splitlines()[0])
    assert features["event_id"] == label["event_id"]
    assert "class" not in features and "features" not in label
    assert report["validation_macro_f1"][report["selected_model"]] >= max(report["validation_macro_f1"].values()) - 0.01


def test_model_load_and_score_provenance(trained):
    output, report = trained
    shadow = ShadowModel.from_directory(output)
    event = application_event()
    observation = shadow.score(event, [{"rule_id": "sigma-rule", "alert_id": "existing-alert"},
                                       {"rule_id": "aegis-ml-isolation-forest", "alert_id": "legacy-ml"}])
    assert observation.event_id == event["event_id"] and observation.model_version == report["model_version"]
    assert observation.asset_id == event["asset_id"] and observation.occurrence_id == event["occurrence_id"]
    assert observation.source_timestamp.isoformat() == event["timestamp"]
    assert observation.sigma_alert_ids == ["existing-alert"]
    assert observation.signal in {"sigma", "combined"}
    assert 0 <= observation.anomaly_score <= 1
    assert shadow.score({**event, "asset_id": "other"}, []) is None
    assert shadow.score({**event, "source_type": "syslog"}, []) is None
    assert shadow.score({**event, "operation": "credentials"}, []) is None


def test_model_integrity_error_disables_load(trained, tmp_path):
    output, report = trained
    artifact_name = report["artifacts"][report["selected_model"]]["file"]
    (tmp_path / "application-evaluation.json").write_bytes((output / "application-evaluation.json").read_bytes())
    (tmp_path / artifact_name).write_bytes(b"invalid")
    with pytest.raises(ValueError, match="integrity"):
        ShadowModel.from_directory(tmp_path)


@pytest.mark.asyncio
async def test_kafka_commits_and_publishes_existing_alerts_before_shadow(monkeypatch):
    calls = []
    event = application_event()
    alert = {"rule_id": "sigma", "alert_id": "a"}

    @asynccontextmanager
    async def db_context():
        yield type("Database", (), {"info": {}})()
        calls.append("committed")

    async def publish(value):
        assert value == alert
        calls.append("published")

    async def observe(value, alerts):
        assert value["event_id"] == event["event_id"] and alerts == [alert]
        calls.append("scored")

    monkeypatch.setattr("app.kafka.get_db_context", db_context)
    claim = AsyncMock(return_value=True)
    monkeypatch.setattr("app.kafka.claim_application_event", claim)
    consumer = TelemetryConsumer(type("Pipeline", (), {"process_event": AsyncMock(return_value=[alert])})(),
                                 type("Publisher", (), {"publish_alert": staticmethod(publish)})(),
                                 type("Shadow", (), {"record": staticmethod(observe)})())
    await consumer._process_message({"schema_version": "1", "source_service": "collector", "payload": event})
    assert calls == ["committed", "published", "scored"]
    claim.return_value = False
    await consumer._process_message(event)
    assert calls == ["committed", "published", "scored", "committed"]


@pytest.mark.asyncio
async def test_shadow_persistence_failure_is_non_enforcing(monkeypatch, trained, caplog):
    shadow = ShadowModel.from_directory(trained[0])

    @asynccontextmanager
    async def unavailable():
        raise RuntimeError("internal fixture details")
        yield

    monkeypatch.setattr("app.offline_ml.shadow.get_db_context", unavailable)
    await shadow.record(application_event(), [])
    assert "Could not persist" in caplog.text
    assert "internal fixture details" not in caplog.text


def test_binary_metrics_and_false_positive_rate():
    result = train.evaluate(["normal", "normal", "denied_access", "abnormal_traffic"],
                            ["anomaly", "normal", "normal", "anomaly"],
                            ["normal", "normal", "denied_access", "abnormal_traffic"],
                            train.BINARY_CLASSES, {"samples": 4})
    assert result["confusion_matrix"] == [[1, 1], [1, 1]]
    assert result["accuracy"] == result["precision"] == result["recall"] == result["f1"] == 0.5
    assert result["false_positive_rate"] == 0.5
    assert result["by_source_class"]["denied_access"] == {"recall": 0.0, "support": 1}


def test_public_import_guards_and_feature_schema(tmp_path):
    manifest = {"source": public_data.SOURCE, "partitions": {}}
    for split, (day, _, _) in public_data.FILES.items():
        path = tmp_path / f"{split}.csv"
        path.write_text(",".join(public_data.COLUMNS) + "\n6,Infinity,3,-1,400,500,Benign\n", encoding="utf-8")
        manifest["partitions"][split] = {"day": day, "sampled_rows": 1, "sha256": train.artifact_hash(path)}
    (tmp_path / "source.json").write_text(json.dumps(manifest), encoding="utf-8")
    data_by_split, _ = train.load_public(tmp_path)
    _, label, group, features = data_by_split["train"][0]
    assert group == public_data.FILES["train"][0] and label == data.NORMAL
    assert tuple(features) == (*public_data.CATEGORICAL, *public_data.NUMERIC)
    assert features["Flow Duration"] is None and features["Tot Bwd Pkts"] is None
    assert features["Protocol"] == "6" and features["TotLen Fwd Pkts"] == 400.0
    (tmp_path / "train.csv").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        train.load_public(tmp_path)


def test_evaluation_api_serves_persisted_report_and_missing_state(trained, monkeypatch):
    output, report = trained
    monkeypatch.setattr(settings, "application_ml_artifact_dir", str(output))
    monkeypatch.setattr(settings, "application_ml_shadow_enabled", True)
    app = FastAPI()
    app.include_router(router)
    app.state.application_shadow = ShadowModel.from_directory(output)
    with TestClient(app) as client:
        result = client.get("/ml/evaluation")
    assert result.status_code == 200
    assert result.json() == {"reports": {"application": report, "public-network": None},
                             "shadow_enabled": True, "active_model_version": report["model_version"]}
