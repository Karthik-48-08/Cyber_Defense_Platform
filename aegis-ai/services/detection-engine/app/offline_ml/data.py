"""Application features, fixture expansion and leakage-resistant partitions."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from uuid import NAMESPACE_URL, uuid5

import pandas as pd

from app.simulation.datasets import FEATURE_COLUMNS, event_row
from app.simulation.fixtures import Scenario, make_plan

VERSION = "aegis-application-ml-v1"
NORMAL = "normal"
CLASSES = (NORMAL, *(item.value for item in Scenario if item != Scenario.NORMAL))
CATEGORICAL = FEATURE_COLUMNS[:3]
NUMERIC = FEATURE_COLUMNS[3:]
REGISTRY = {item["application_id"]: item for item in json.loads(
    (Path(__file__).resolve().parents[1] / "monitored_applications.json").read_text(encoding="utf-8")
)}
OPERATIONS = {
    "login": "authentication", "logout": "authentication", "register": "authentication",
    "catalog_view": "catalog", "cart_update": "cart", "order_place": "order",
    "profile_view": "profile", "directory_view": "directory", "leave_list": "leave",
    "leave_request": "leave", "leave_review": "authorization", "leave_decide": "authorization",
    "restricted_resource_access": "authorization", "request_summary": "traffic", "read_summary": "data_access",
}
ROUTINE_OPERATIONS = {
    "aegis-demo-store": ("register", "login", "logout", "catalog_view", "cart_update", "order_place"),
    "aegis-employee-portal": ("login", "logout", "profile_view", "directory_view", "leave_list",
                              "leave_request", "leave_review", "leave_decide"),
}
OUTCOMES = {"success", "invalid", "denied", "rate_limited", "conflict", "error"}
PARTITIONS = ("train", "validation", "test")


def application_features(event):
    operation = event.get("operation")
    category = event.get("category")
    outcome = event.get("outcome")
    known_operation = isinstance(operation, str) and OPERATIONS.get(operation) == category
    counts = event.get("features")
    counts = counts if isinstance(counts, dict) else {}
    features = {"category": category if known_operation else None,
                "operation": operation if known_operation else None,
                "outcome": outcome if isinstance(outcome, str) and outcome in OUTCOMES else None}
    for name in NUMERIC:
        count = counts.get(name)
        features[name] = count if type(count) is int and 0 <= count <= 100000 else None
    return features


def feature_frame(rows, categorical=CATEGORICAL, numerical=NUMERIC):
    data = pd.DataFrame.from_records(rows, columns=[*categorical, *numerical])
    for name in categorical:
        data[name] = data[name].map(lambda value: value if isinstance(value, str) and value else float("nan"))
    for name in numerical:
        data[name] = pd.to_numeric(data[name], errors="coerce").astype(float)
        data[name] = data[name].where(data[name].between(0, 1e15))
    return data


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _vary(event, label, split, random):
    """Vary observations within each class using overlapping ranges and outcomes."""
    category = event["category"]
    if category in {"authentication", "authorization"} and event["operation"] not in {"logout", "register"}:
        denied = category == "authorization"
        strong = "denied" if denied else "rate_limited"
        outcomes = ("success", "invalid", strong)
        weights = (2, 3, 5) if label != NORMAL else (7, 2, 1)
        event["outcome"] = random.choices(outcomes, weights)[0]
    if (category == "authentication" and event["operation"] == "login") or category == "authorization":
        center, spread = (125, 85) if label != NORMAL else (44, 65)
        feature = "request_count"
    elif category == "traffic":
        center, spread = (335, 150) if label != NORMAL else (135, 120)
        feature = "request_count"
    elif category == "data_access":
        center, spread = (87, 48) if label != NORMAL else (28, 37)
        feature = "record_count"
        event["features"] = {"request_count": random.randint(1, 9)}
    else:
        return
    # Whole held-out fixture family has closer distributions and more missing observations.
    if split == "test":
        center += (10 if category == "data_access" else 34) * (1 if label == NORMAL else -1)
    counts = event.setdefault("features", {})
    counts.pop(feature, None)
    if random.random() >= (0.16 if split == "test" else 0.065):
        counts[feature] = max(0, center + random.randint(-spread, spread))


def custom_records(seed, repetitions, *, independent_variation=False):
    random = Random(seed)
    partitions = {name: [] for name in PARTITIONS}
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for app in REGISTRY.values():
        run = uuid5(NAMESPACE_URL, f"{VERSION}/{seed}/{app['application_id']}/routine-controls")
        for operation in ROUTINE_OPERATIONS[app["application_id"]]:
            occurrence = str(uuid5(run, operation))
            event = {"occurrence_id": occurrence, "timestamp": timestamp.isoformat(),
                     "application_id": app["application_id"], "category": OPERATIONS[operation],
                     "operation": operation, "outcome": "success"}
            row = event_row(event, occurrence, app["asset_id"])
            row.update({"source_type": "application", "log_type": "application", "routine_control": True})
            partitions["train"].append((row, NORMAL, str(run), application_features(event)))
        for split in PARTITIONS:
            count = repetitions if split == "train" else max(4, repetitions // 3)
            for scenario in Scenario:
                for index in range(count):
                    run = uuid5(NAMESPACE_URL, f"{VERSION}/{seed}/{app['application_id']}/{split}/{scenario.value}/{index}")
                    plan, truth = make_plan(app, scenario, run, random.randrange(2**31), timestamp)
                    for position, event in enumerate(plan):
                        label = truth[event["occurrence_id"]]["expected_class"]
                        _vary(event, label, split, random)
                        if independent_variation and split == "test":
                            # Aggregate measurement drift shared across classes, with no label-dependent transform.
                            for field, value in (event.get("features") or {}).items():
                                event["features"][field] = int(value * random.uniform(0.67, 1.45))
                        occurrence = str(uuid5(run, str(position)))
                        event["occurrence_id"] = occurrence
                        model_row = event_row(event, occurrence, app["asset_id"])
                        model_row.update(source_type="application", log_type="application")
                        partitions[split].append((model_row, label, str(run), application_features(event)))
    return partitions


def deduplicate(partitions):
    """Keep runs in fixed partitions; reserve identical feature vectors for one split."""
    result = {}
    train_controls = {digest(features) for row, _, _, features in partitions["train"] if row.get("routine_control")}
    reserved = set(train_controls)
    for split in reversed(PARTITIONS):
        if split == "train":
            reserved.difference_update(train_controls)
        seen_vectors, seen_labels = set(), set()
        result[split] = []
        for row, label, group, features in partitions[split]:
            fingerprint = digest(features)
            pair = (fingerprint, label)
            if fingerprint not in reserved and pair not in seen_labels:
                result[split].append((row, label, group, features))
                seen_labels.add(pair)
                seen_vectors.add(fingerprint)
        reserved.update(seen_vectors)
    return result


def distributions(partitions):
    return {split: {"rows": len(records), "classes": dict(sorted(Counter(row[1] for row in records).items())),
                    "groups": len({row[2] for row in records}),
                    "applications": dict(sorted(Counter(row[0]["application_id"] for row in records
                                                         if "application_id" in row[0]).items()))}
            for split, records in partitions.items()}


def export_custom(directory, partitions):
    directory.mkdir(parents=True, exist_ok=True)
    for split, records in partitions.items():
        with (directory / f"{split}-features.jsonl").open("w", encoding="utf-8") as features_file, (
            directory / f"{split}-labels.jsonl"
        ).open("w", encoding="utf-8") as labels_file:
            for row, label, group, features in records:
                identity = {key: row[key] for key in ("event_id", "application_id", "asset_id", "timestamp")}
                features_file.write(json.dumps({**identity, "features": features}, sort_keys=True) + "\n")
                labels_file.write(json.dumps({"event_id": row["event_id"], "class": label, "group": group}, sort_keys=True) + "\n")
