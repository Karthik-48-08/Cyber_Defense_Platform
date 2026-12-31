"""Train, evaluate and persist offline models for each independent feature schema."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter_ns
from zipfile import ZipFile

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_recall_fscore_support
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from app.engines.ml_engine import make_isolation_forest
from app.engines.sigma_engine import SigmaRuleEngine
from app.offline_ml import data, public_data

TRAINER_VERSION = "1"
CANDIDATE_PREFERENCE = ("logistic_regression", "random_forest")
BINARY_CLASSES = ("normal", "anomaly")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def artifact_hash(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def write_json(path, value):
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    partial.replace(path)


def preprocessor(categorical, numeric):
    return ColumnTransformer([
        ("categories", Pipeline([
            ("missing", SimpleImputer(strategy="constant", fill_value="__missing__")),
            ("one_hot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]), list(categorical)),
        ("counts", Pipeline([
            ("median", SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True)),
            ("scale", StandardScaler()),
        ]), list(numeric)),
    ])


def as_binary(labels):
    return np.where(np.asarray(labels) == data.NORMAL, "normal", "anomaly")


def metrics(truth, predictions, labels):
    matrix = confusion_matrix(truth, predictions, labels=labels)
    precision, recall, f1, support = precision_recall_fscore_support(truth, predictions, labels=labels, zero_division=0)
    return {"accuracy": accuracy_score(truth, predictions), "macro_f1": float(np.mean(f1)),
            "labels": list(labels), "confusion_matrix": matrix.tolist(),
            "per_class": {str(label): {"precision": float(precision[index]), "recall": float(recall[index]),
                                      "f1": float(f1[index]), "support": int(support[index])}
                          for index, label in enumerate(labels)}}


def timing(records, predict, limit=120):
    sample = np.linspace(0, len(records) - 1, min(limit, len(records)), dtype=int)
    values = []
    predict(int(sample[0]))
    for index in sample:
        start = perf_counter_ns()
        predict(int(index))
        values.append((perf_counter_ns() - start) / 1e6)
    return {"median_ms": float(np.median(values)), "p95_ms": float(np.percentile(values, 95)), "samples": len(values)}


def evaluate(truth, predictions, source_classes, classification_classes, latency):
    truth_binary, pred_binary = as_binary(truth), as_binary(predictions)
    result = metrics(truth_binary, pred_binary, BINARY_CLASSES)
    (tn, fp), _ = result["confusion_matrix"]
    result.update(result["per_class"]["anomaly"])
    result["false_positive_rate"] = fp / (tn + fp) if tn + fp else None
    result["latency"] = latency
    sources = np.asarray(source_classes)
    result["by_source_class"] = {}
    for label, support in sorted(Counter(sources).items()):
        expected = "normal" if label == data.NORMAL else "anomaly"
        result["by_source_class"][str(label)] = {"recall": float(np.mean(pred_binary[sources == label] == expected)),
                                                 "support": support}
    if classification_classes != BINARY_CLASSES:
        result["classification"] = metrics(truth, predictions, classification_classes)
    return result


def load_public(directory):
    with (directory / "source.json").open(encoding="utf-8") as stream:
        source = json.load(stream)
    if source["source"] != public_data.SOURCE:
        raise ValueError("Expected official CSE-CIC-IDS2018 source")
    partitions = {}
    for split in data.PARTITIONS:
        path = directory / f"{split}.csv"
        metadata = source["partitions"][split]
        if artifact_hash(path) != metadata["sha256"]:
            raise ValueError(f"Public dataset checksum mismatch for {split}")
        raw = pd.read_csv(path, dtype=str)
        if len(raw) != metadata["sampled_rows"] or tuple(raw.columns) != public_data.COLUMNS:
            raise ValueError(f"Public dataset schema mismatch for {split}")
        source_labels = raw["Label"].str.strip().replace({"Benign": data.NORMAL})
        if source_labels.isna().any():
            raise ValueError(f"Missing public benchmark labels in {split}")
        raw["Protocol"] = raw["Protocol"].where(raw["Protocol"].str.fullmatch(r"[0-9]{1,3}", na=False))
        frame = data.feature_frame(raw.to_dict("records"), public_data.CATEGORICAL, public_data.NUMERIC)
        features = frame.astype(object).where(pd.notna(frame), None).to_dict("records")
        partitions[split] = [({}, label, metadata["day"], row) for label, row in zip(source_labels, features, strict=True)]
    return partitions, source


def live_companion(path):
    if path is None:
        return None
    with ZipFile(path) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        rows = [json.loads(line) for line in bundle.read("events.jsonl").splitlines()]
        labels = {item["event_id"]: item["expected_class"]
                  for item in (json.loads(line) for line in bundle.read("labels.jsonl").splitlines())}
    observed = [row for row in rows if not row["simulation_run_id"] and labels[row["event_id"]] == "unlabeled"]
    return {"snapshot_id": manifest.get("dataset_id"), "sha256": artifact_hash(path), "rows": len(observed),
            "by_application": dict(sorted(Counter(row["application_id"] for row in observed).items()))}


def run_training(partitions, output, kind, seed, source, live=None, sigma_path=None):
    categorical, numeric, classes = ((data.CATEGORICAL, data.NUMERIC, data.CLASSES) if kind == "application"
                                     else (public_data.CATEGORICAL, public_data.NUMERIC, BINARY_CLASSES))
    clean = data.deduplicate(partitions)
    frames, truths, source_labels = {}, {}, {}
    for split, records in clean.items():
        source_labels[split] = np.array([record[1] for record in records])
        truths[split] = source_labels[split] if kind == "application" else as_binary(source_labels[split])
        if set(truths[split]) != set(classes):
            raise ValueError(f"{kind} {split} is missing one or more required classes")
        frames[split] = data.feature_frame([record[3] for record in records], categorical, numeric)

    dataset_id = data.digest({split: [(row.get("application_id"), label, group, features)
                                     for row, label, group, features in records] for split, records in clean.items()})
    trained_at = utc_now()
    metrics_by_model, models, validation, parameters = {}, {}, {}, {}
    candidates = {
        "logistic_regression": LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed),
        "random_forest": RandomForestClassifier(n_estimators=120, min_samples_leaf=4, max_depth=12,
                                                  class_weight="balanced_subsample", random_state=seed, n_jobs=1),
    }
    train, valid, test = (frames[name] for name in data.PARTITIONS)
    y_train, y_valid, y_test = (truths[name] for name in data.PARTITIONS)
    for name, classifier in candidates.items():
        model = Pipeline([("preprocess", preprocessor(categorical, numeric)), ("classifier", classifier)])
        model.fit(train, y_train)
        models[name] = model
        parameters[name] = classifier.get_params()
        validation[name] = float(f1_score(y_valid, model.predict(valid), labels=classes, average="macro"))

    # Fix the selection before scoring the held-out test data.
    best = max(validation.values())
    selected = next(name for name in CANDIDATE_PREFERENCE if best - validation[name] <= 0.01)
    for name, model in models.items():
        metrics_by_model[name] = evaluate(y_test, model.predict(test), source_labels["test"], classes,
                                         timing(test, lambda index: model.predict(test.iloc[[index]])))

    normal = y_train == data.NORMAL
    isolation = Pipeline([("preprocess", preprocessor(categorical, numeric)), ("classifier", make_isolation_forest(seed=seed))])
    isolation.fit(train.loc[normal])
    scores = isolation.decision_function(valid)
    thresholds = np.unique(np.append(np.percentile(scores, np.linspace(0, 100, 101)), 0.0))
    threshold = max(thresholds, key=lambda point: (f1_score(as_binary(y_valid), np.where(scores < point, "anomaly", "normal"),
                                                          pos_label="anomaly", zero_division=0), -abs(point)))
    predict_isolation = lambda features: np.where(isolation.decision_function(features) < threshold, "anomaly", "normal")
    metrics_by_model["isolation_forest"] = evaluate(y_test, predict_isolation(test), source_labels["test"], BINARY_CLASSES,
                                                   timing(test, lambda index: predict_isolation(test.iloc[[index]])))
    parameters["isolation_forest"] = {**isolation["classifier"].get_params(), "validation_threshold": float(threshold),
                                     "normal_training_rows": int(normal.sum())}
    models["isolation_forest"] = isolation

    if sigma_path is not None:
        sigma = SigmaRuleEngine(str(sigma_path))
        if not sigma.load_rules():
            raise ValueError("Sigma rules unavailable")
        sigma_events = []
        for row, _, _, features in clean["test"]:
            event = dict(row)
            event["features"] = {key: features[key] for key in numeric if features[key] is not None}
            sigma_events.append(event)
        predict_sigma = lambda index: "anomaly" if sigma.match_event(sigma_events[index]) else "normal"
        metrics_by_model["sigma"] = evaluate(y_test, [predict_sigma(index) for index in range(len(test))],
                                             source_labels["test"], BINARY_CLASSES, timing(test, predict_sigma))
        source["sigma_rules_sha256"] = {
            str(path.relative_to(sigma_path)): artifact_hash(path) for path in sorted(sigma_path.rglob("*.y*ml"))
        }

    output.mkdir(parents=True, exist_ok=True)
    model_version = f"{kind}-v{TRAINER_VERSION}-{seed}-{dataset_id[:12]}"
    artifacts = {}
    for name, model in models.items():
        filename = f"{model_version}-{name}.joblib"
        path = output / filename
        partial = path.with_suffix(".tmp")
        joblib.dump({"pipeline": model, "threshold": float(threshold) if name == "isolation_forest" else None},
                    partial, compress=3)
        partial.replace(path)
        artifacts[name] = {"file": filename, "sha256": artifact_hash(path), "parameters": parameters[name]}

    if kind == "application":
        data.export_custom(output / "application-data" / dataset_id[:12], clean)
    report = {"kind": kind, "model_version": model_version, "dataset_sha256": dataset_id, "seed": seed,
              "sklearn_version": sklearn.__version__, "trained_at": trained_at, "evaluated_at": utc_now(),
              "selected_model": selected, "validation_macro_f1": validation,
              "categorical_features": list(categorical), "numerical_features": list(numeric), "classes": list(classes),
              "source": source, "raw_splits": data.distributions(partitions), "splits": data.distributions(clean),
              "live_companion": live, "results": metrics_by_model, "artifacts": artifacts}
    write_json(output / f"{kind}-evaluation.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("ml-artifacts"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--runs-per-app-scenario", type=int, default=150)
    parser.add_argument("--sigma", type=Path, default=Path("sigma_rules"))
    parser.add_argument("--public-input", type=Path)
    parser.add_argument("--live-export", type=Path)
    parser.add_argument("--only-public", action="store_true")
    args = parser.parse_args()
    if args.only_public and args.public_input is None:
        parser.error("--only-public requires --public-input")
    if not args.only_public:
        report = run_training(data.custom_records(args.seed, args.runs_per_app_scenario), args.output, "application",
                              args.seed, {"dataset_version": data.VERSION, "runs_per_app_scenario": args.runs_per_app_scenario},
                              live=live_companion(args.live_export), sigma_path=args.sigma)
        print(f"application: {report['model_version']} selected {report['selected_model']}")
    if args.public_input:
        partitions, source = load_public(args.public_input)
        report = run_training(partitions, args.output, "public-network", args.seed, source)
        print(f"public-network: {report['model_version']} selected {report['selected_model']}")


if __name__ == "__main__":
    main()
