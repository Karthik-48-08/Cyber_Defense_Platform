"""Immutable lab dataset snapshots and deterministic, labeled export bundles."""
from __future__ import annotations

import csv
import io
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import httpx
from sqlalchemy import select

from app.config import settings
from app.models import ApplicationReceipt, SimulationDataset, SimulationRun
from app.simulation.engine import ACTIVE_STATES

DATASET_VERSION = "aegis-application-events-v1"
FEATURE_COLUMNS = ("category", "operation", "outcome", "request_count", "record_count")
EVENT_COLUMNS = ("event_id", "occurrence_id", "simulation_run_id", "timestamp", "application_id", "asset_id",
                 "category", "event_type", "operation", "outcome")
LABEL_COLUMNS = ("event_id", "occurrence_id", "expected_class", "expected_incident_group", "split_group")
LIVE_LIMIT = 500
SCHEMA = {
    "version": DATASET_VERSION,
    "events": {name: "nullable UUID" if name == "simulation_run_id" else "UTC timestamp" if name == "timestamp" else "string" for name in EVENT_COLUMNS},
    "features": {name: "nullable integer" if name.endswith("_count") else "string" for name in FEATURE_COLUMNS},
    "labels": {"event_id": "string", "occurrence_id": "UUID", "expected_class": "string; unlabeled for live events",
               "expected_incident_group": "nullable fixture group", "split_group": "keep the entire group in one split"},
    "training_allowlist": "Use only features in JSONL, or columns prefixed with feature_ in CSV.",
}


def event_row(event: dict, event_id: str, asset: str) -> dict:
    features = {key: event[key] for key in FEATURE_COLUMNS[:3]}
    counts = event.get("features") or {}
    for key in FEATURE_COLUMNS[3:]:
        count = counts.get(key)
        features[key] = count if type(count) is int and 0 <= count <= 100000 else None
    return {
        "event_id": event_id, "occurrence_id": event["occurrence_id"], "simulation_run_id": event.get("simulation_run_id"),
        "timestamp": event["timestamp"], "application_id": event["application_id"], "asset_id": asset,
        "category": event["category"], "event_type": "application", "operation": event["operation"], "outcome": event["outcome"],
        "features": features,
    }


def assemble(records):
    rows, labels, seen = [], [], set()
    duplicates = 0
    for row, expected in sorted(records, key=lambda item: (item[0]["timestamp"], item[0]["event_id"])):
        identity = (row["application_id"], row["asset_id"], row["occurrence_id"])
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        rows.append(row)
        group = f"run:{row['simulation_run_id']}" if row["simulation_run_id"] else f"live:{row['asset_id']}:{row['timestamp'][:10]}"
        labels.append({"event_id": row["event_id"], "occurrence_id": row["occurrence_id"], **expected, "split_group": group})
    return rows, labels, duplicates


async def live_events(assets: list[str], captured_at: datetime) -> list[dict]:
    origin = settings.elasticsearch_url.rstrip("/")
    if origin not in {"http://elasticsearch:9200", "http://127.0.0.1:9200", "http://localhost:9200"}:
        raise ValueError("Lab Elasticsearch is required for the live sample")
    query = {
        "query": {"bool": {
            "filter": [{"term": {"event_type": "application"}}, {"terms": {"asset_id": assets}},
                       {"range": {"@timestamp": {"gte": (captured_at - timedelta(hours=24)).isoformat(), "lte": captured_at.isoformat()}}}],
            "must_not": [{"exists": {"field": "simulation_run_id"}}],
        }},
        "_source": ["@timestamp", "event_id", "asset_id", "application_id", "occurrence_id", "category", "operation", "outcome", "features"],
        "size": LIVE_LIMIT, "sort": [{"@timestamp": "desc"}, {"event_id": "asc"}],
    }
    async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
        response = await client.post(f"{origin}/aegis-events-*/_search", json=query)
        response.raise_for_status()
    return [hit["_source"] for hit in response.json()["hits"]["hits"]]


async def snapshot(db, assets: list[str], run_ids: list[UUID] | None, include_live: bool) -> SimulationDataset:
    captured_at = datetime.now(timezone.utc)
    runs_query = select(SimulationRun).where(SimulationRun.status.not_in(ACTIVE_STATES)).order_by(SimulationRun.created_at.desc()).limit(50)
    if run_ids is not None:
        runs_query = runs_query.where(SimulationRun.id.in_(run_ids))
    runs = (await db.execute(runs_query)).scalars().all()
    if run_ids is not None and {run.id for run in runs} != set(run_ids):
        raise ValueError("Choose existing runs that have finished processing")
    receipts = (await db.execute(select(ApplicationReceipt).where(
        ApplicationReceipt.simulation_run_id.in_([str(run.id) for run in runs])
    ))).scalars().all()
    ids = {(receipt.simulation_run_id, receipt.occurrence_id): receipt.event_id for receipt in receipts}
    records = []
    for run in runs:
        for event in run.events:
            occurrence = event["occurrence_id"]
            if event_id := ids.get((str(run.id), occurrence)):
                records.append((event_row(event, event_id, run.asset_id), run.truth[occurrence]))
    if include_live:
        for event in await live_events(assets, captured_at):
            if not all(isinstance(event.get(key), str) for key in ("@timestamp", "event_id", "occurrence_id", "application_id", "asset_id", "category", "operation", "outcome")):
                continue
            event["timestamp"] = event.pop("@timestamp")
            records.append((event_row(event, event["event_id"], event["asset_id"]), {"expected_class": "unlabeled", "expected_incident_group": None}))
    events, truth, duplicate_count = assemble(records)
    if not events:
        raise ValueError("The selection has no processed events to export")
    dataset_id = uuid4()
    manifest = {
        "dataset_id": str(dataset_id), "version": DATASET_VERSION, "created_at": captured_at.isoformat(),
        "samples": len(events), "class_distribution": dict(Counter(label["expected_class"] for label in truth)),
        "application_distribution": dict(Counter(event["application_id"] for event in events)),
        "duplicates_removed": duplicate_count,
        "live_sample": {"included": include_live, "maximum_events": LIVE_LIMIT, "hours": 24},
        "runs": [{"id": str(run.id), "scenario": run.scenario, "seed": run.seed,
                  "fixture_version": run.fixture_version, "application_id": run.application_id} for run in runs],
    }
    result = SimulationDataset(id=dataset_id, created_at=captured_at, manifest=manifest, events=events, truth=truth)
    db.add(result)
    await db.commit()
    return result


def jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)


def csv_rows(rows: list[dict], columns: tuple[str, ...]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def archive(dataset: SimulationDataset, export_format: str) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as bundle:
        def write(name: str, content: str):
            bundle.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED)

        write("manifest.json", json.dumps(dataset.manifest, sort_keys=True, indent=2))
        write("schema.json", json.dumps(SCHEMA, sort_keys=True, indent=2))
        if export_format == "jsonl":
            write("events.jsonl", jsonl(dataset.events))
            write("labels.jsonl", jsonl(dataset.truth))
        else:
            flat_events = [{**row, **{f"feature_{key}": value for key, value in row["features"].items()}} for row in dataset.events]
            write("events.csv", csv_rows(flat_events, EVENT_COLUMNS + tuple(f"feature_{name}" for name in FEATURE_COLUMNS)))
            write("labels.csv", csv_rows(dataset.truth, LABEL_COLUMNS))
    return buffer.getvalue()
