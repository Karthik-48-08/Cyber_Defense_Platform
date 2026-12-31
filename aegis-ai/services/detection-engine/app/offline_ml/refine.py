"""Evaluate conservative application shadow policies on a new holdout."""
import json
from pathlib import Path

import joblib
import numpy as np

from app.offline_ml import data
from app.offline_ml.train import BINARY_CLASSES, artifact_hash, evaluate, timing, utc_now, write_json

SEED = 717
PARTITION_SIZE = 180
TARGET_FPR = 0.20


def predictions(model, frame, threshold):
    probabilities = model.predict_proba(frame)
    normal = list(model.classes_).index(data.NORMAL)
    return np.where(1 - probabilities[:, normal] >= threshold, "anomaly", data.NORMAL)


def refine(directory: Path):
    previous = json.loads((directory / "application-evaluation.json").read_text(encoding="utf-8"))
    records = data.custom_records(SEED, PARTITION_SIZE, independent_variation=True)
    # All fitting took place in Milestone 5. The new experiment uses only validation and holdout.
    records["train"] = []
    old_data = directory / "application-data" / previous["dataset_sha256"][:12]
    existing = set()
    for path in old_data.glob("*-features.jsonl"):
        existing.update(data.digest(json.loads(line)["features"]) for line in path.read_text().splitlines())
    if not existing:
        raise ValueError("Milestone 5 feature exports are required")
    records = {name: [item for item in rows if data.digest(item[3]) not in existing] for name, rows in records.items()}
    clean = data.deduplicate(records)
    valid, heldout = [data.feature_frame([record[3] for record in clean[name]]) for name in ("validation", "test")]
    expected = {name: [record[1] for record in clean[name]] for name in ("validation", "test")}
    if any(set(labels) != set(data.CLASSES) for labels in expected.values()):
        raise ValueError("Independent partition lacks required class coverage")
    candidates = {}
    labels = np.asarray(expected["validation"])
    for name in ("logistic_regression", "random_forest"):
        artifact = previous["artifacts"][name]
        path = directory / artifact["file"]
        if artifact_hash(path) != artifact["sha256"]:
            raise ValueError("Model artifact checksum mismatch")
        model = joblib.load(path)["pipeline"]
        probabilities = model.predict_proba(valid)
        scores = 1 - probabilities[:, list(model.classes_).index(data.NORMAL)]
        for threshold in np.linspace(0.50, 1.0, 101):
            result = evaluate(labels, np.where(scores >= threshold, "anomaly", data.NORMAL), labels, BINARY_CLASSES, {})
            if result["false_positive_rate"] <= TARGET_FPR:
                selection = (result["f1"], -result["false_positive_rate"], float(threshold))
                if name not in candidates or selection > candidates[name][0]:
                    candidates[name] = (selection, model, result)
    selected = max(candidates, key=lambda name: candidates[name][0])
    (score, _, threshold), model, validation_result = candidates[selected]
    baseline = candidates[previous["selected_model"]][1]
    truth = expected["test"]
    comparison = {
        "baseline": evaluate(truth, baseline.predict(heldout), truth, data.CLASSES,
                             timing(heldout, lambda i: baseline.predict(heldout.iloc[[i]]))),
        "refined": evaluate(truth, predictions(model, heldout, threshold), truth, BINARY_CLASSES,
                            timing(heldout, lambda i: predictions(model, heldout.iloc[[i]], threshold))),
    }
    fingerprint = data.digest({split: [(item[1], item[2], item[3]) for item in clean[split]] for split in ("validation", "test")})
    output = {"source_model_version": previous["model_version"], "dataset_sha256": fingerprint, "seed": SEED,
              "tested_at": utc_now(), "policy": selected, "threshold": threshold, "validation_fpr_ceiling": TARGET_FPR,
              "validation": validation_result, "splits": data.distributions(clean), "results": comparison,
              "previous_application_metrics": previous["results"][previous["selected_model"]],
              "excluded_previous_unique_vectors": len(existing), "selected_on": "validation",
              "public_network_status": "offline_unchanged"}
    write_json(directory / "application-refinement.json", output)
    return output


if __name__ == "__main__":
    result = refine(Path("ml-artifacts"))
    print(json.dumps({key: result[key] for key in ("policy", "threshold", "splits", "results")}))
