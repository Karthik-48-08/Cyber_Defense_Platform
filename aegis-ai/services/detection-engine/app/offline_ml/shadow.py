"""Local-only model loader and evidence-only application observations."""
import asyncio
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
import logging
from pathlib import Path
import re
from uuid import UUID

import joblib
import sklearn

from app.database import get_db_context
from app.models import ApplicationMLObservation
from app.offline_ml.data import CATEGORICAL, NUMERIC, NORMAL, REGISTRY, application_features, feature_frame

logger = logging.getLogger(__name__)
LEGACY_ML_RULE = "aegis-ml-isolation-forest"


def read_report(directory, kind):
    path = Path(directory) / f"{kind}-evaluation.json"
    try:
        with path.open(encoding="utf-8") as stream:
            report = json.load(stream)
    except FileNotFoundError:
        return None
    if not isinstance(report, dict) or report.get("kind") != kind:
        raise ValueError("Evaluation report is invalid")
    return report


class ShadowModel:
    def __init__(self, report, pipeline):
        self.version = report["model_version"]
        self.name = report["selected_model"]
        self.pipeline = pipeline

    @classmethod
    def from_directory(cls, directory):
        report = read_report(directory, "application")
        if report is None:
            raise ValueError("Application evaluation report is missing")
        if (report["categorical_features"], report["numerical_features"], report["sklearn_version"]) != (
            list(CATEGORICAL), list(NUMERIC), sklearn.__version__
        ):
            raise ValueError("Application model schema or scikit-learn version is incompatible")
        version = report["model_version"]
        name = report["selected_model"]
        if not re.fullmatch(r"application-v[0-9]+-[-0-9]+-[0-9a-f]{12}", version) or name not in {
            "logistic_regression", "random_forest"
        }:
            raise ValueError("Application model version is invalid")
        artifact = report["artifacts"][name]
        filename = f"{version}-{name}.joblib"
        if artifact["file"] != filename:
            raise ValueError("Application artifact name is invalid")
        content = (Path(directory) / filename).read_bytes()
        if sha256(content).hexdigest() != artifact["sha256"]:
            raise ValueError("Application model integrity check failed")
        # Joblib is executable serialization. Only point this loader at trusted local training output.
        bundle = joblib.load(BytesIO(content))
        return cls(report, bundle["pipeline"])

    def score(self, event, alerts):
        target = REGISTRY.get(event.get("application_id"))
        if (event.get("source_type") != "application" or not target or
                (event.get("asset_id"), event.get("environment")) != (target["asset_id"], target["environment"])):
            return None
        occurrence_id = str(UUID(event["occurrence_id"]))
        timestamp = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
        if timestamp.tzinfo is None or not re.fullmatch(r"[A-Za-z0-9_-]{1,255}", event["event_id"]):
            return None
        evidence = application_features(event)
        if evidence["operation"] is None or evidence["outcome"] is None:
            return None
        frame = feature_frame([evidence])
        probabilities = dict(zip(self.pipeline.classes_, self.pipeline.predict_proba(frame)[0], strict=True))
        predicted = str(max(probabilities, key=probabilities.get))
        sigma_ids = [alert["alert_id"] for alert in alerts if alert.get("rule_id") != LEGACY_ML_RULE]
        anomalous = predicted != NORMAL
        signal = "combined" if anomalous and sigma_ids else "ml" if anomalous else "sigma" if sigma_ids else "none"
        return ApplicationMLObservation(
            application_id=target["application_id"], asset_id=target["asset_id"], occurrence_id=occurrence_id,
            event_id=event["event_id"], source_timestamp=timestamp, simulation_run_id=event.get("simulation_run_id"),
            model_version=self.version, model_name=self.name, prediction=predicted,
            anomaly_score=float(1 - probabilities[NORMAL]), confidence=float(probabilities[predicted]),
            signal=signal, feature_evidence=evidence, sigma_alert_ids=sigma_ids,
        )

    async def record(self, event, alerts):
        if event.get("source_type") != "application":
            return
        try:
            observation = await asyncio.to_thread(self.score, event, alerts)
            if observation is not None:
                async with get_db_context() as db:
                    db.add(observation)
        except Exception:
            # Keep optional scoring failures out of the alert pipeline and avoid logging raw telemetry.
            logger.warning("Could not persist an application shadow observation")
