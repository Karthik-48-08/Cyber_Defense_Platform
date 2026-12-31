"""
Telemetry ingestion endpoints.

POST /telemetry/events        — single event (from agents)
POST /telemetry/events/batch  — bulk ingest (from log shippers)
POST /telemetry/syslog        — syslog UDP relay
GET  /telemetry/stats         — ingestion statistics
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, UUID4, model_validator

import sys
sys.path.insert(0, "/shared/python")
from aegis_common.kafka import Topics
from aegis_common.logging import get_logger

from app.normalizer import normalizer

logger = get_logger(__name__)
router = APIRouter(tags=["Telemetry Ingestion"])

# In-memory ingestion counters (Prometheus metrics cover persistence)
_stats: dict[str, int] = {
    "total_received": 0,
    "total_indexed": 0,
    "total_index_errors": 0,
    "total_errors": 0,
}


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
slug_adapter = TypeAdapter(Slug)


class ApplicationFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_count: int | None = Field(None, ge=0, le=100000, strict=True)
    record_count: int | None = Field(None, ge=0, le=100000, strict=True)


class ApplicationEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: Slug
    environment: Slug
    occurrence_id: UUID4
    timestamp: AwareDatetime
    category: Slug
    operation: Slug
    outcome: Literal["success", "invalid", "denied", "rate_limited", "conflict", "error"]
    simulation_run_id: UUID4 | None = None
    features: ApplicationFeatures | None = None


class EventIngest(BaseModel):
    """Single event from an agent or log forwarder."""
    source_type: str = Field(
        ...,
        description="Log format: windows_event | syslog | auditd | netflow | dns | auth | process | application | generic",
    )
    asset_id: str | None = Field(None, description="Asset UUID if known")
    payload: dict[str, Any] = Field(..., description="Raw log payload")

    @model_validator(mode="after")
    def validate_application_event(self):
        if self.source_type == "application":
            slug_adapter.validate_python(self.asset_id)
            self.payload = ApplicationEvent.model_validate(self.payload).model_dump(mode="json", exclude_none=True)
        return self


class BatchIngest(BaseModel):
    """Bulk ingest — up to 1000 events per request."""
    events: list[EventIngest] = Field(..., max_length=1000)


class IngestResponse(BaseModel):
    accepted: int
    failed: int
    event_ids: list[str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _get_es_client():
    """Lazy Elasticsearch client."""
    from app.config import get_settings
    settings = get_settings()
    return settings.elasticsearch_url


def _event_index(event: dict[str, Any]) -> str:
    day = datetime.now(timezone.utc)
    if event["event_type"] == "application":
        day = datetime.fromisoformat(event["@timestamp"].replace("Z", "+00:00")).astimezone(timezone.utc)
    return f"aegis-events-{day:%Y.%m.%d}"


async def _index_event(es_url: str, event: dict[str, Any]) -> bool:
    """Index a normalized event under a repeatable document address."""
    index = _event_index(event)
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{es_url}/{index}/_doc/{event['event_id']}",
                json=event,
            )
            if resp.status_code in (200, 201):
                return True
            logger.warning("elasticsearch_index_rejected", status=resp.status_code)
    except Exception as e:
        logger.error("elasticsearch_index_failed", error_type=type(e).__name__, error=str(e))
    return False


async def _publish_to_kafka(event: dict[str, Any]) -> bool:
    """Publish normalized event to Kafka for real-time detection."""
    try:
        from app.kafka_client import get_producer
        producer = await get_producer()
        key = event.get("asset_id") or event.get("asset_hostname") or event.get("asset_ip")
        await producer.publish(
            topic=Topics.TELEMETRY_NORMALIZED,
            payload=event,
            source_service="telemetry-collector",
            key=key if isinstance(key, str) else None,
        )
        return True
    except Exception as e:
        logger.error("kafka_publish_failed", error=str(e))
        return False


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post(
    "/telemetry/events",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a single telemetry event",
)
async def ingest_event(body: EventIngest) -> IngestResponse:
    """
    Accept a single log event, normalize it, index to Elasticsearch,
    and publish to Kafka for real-time detection.
    """
    _stats["total_received"] += 1
    es_url = await _get_es_client()

    normalized = normalizer.normalize(body.payload, body.source_type)
    if body.asset_id:
        normalized["asset_id"] = body.asset_id

    # Publish raw to Kafka first (for replay capability)
    try:
        from app.kafka_client import get_producer
        producer = await get_producer()
        await producer.publish(
            topic=Topics.TELEMETRY_RAW,
            payload={"source_type": body.source_type, "raw": body.payload,
                     **({"asset_id": body.asset_id} if body.source_type == "application" else {})},
            source_service="telemetry-collector",
        )
    except Exception as e:
        logger.warning("raw_kafka_publish_failed", error=str(e))

    # Index normalized event to Elasticsearch
    success = await _index_event(es_url, normalized)

    _stats["total_indexed"] += int(success)
    _stats["total_index_errors"] += int(not success)
    if (success or body.source_type != "application") and await _publish_to_kafka(normalized):
        return IngestResponse(accepted=1, failed=0, event_ids=[normalized["event_id"]])
    _stats["total_errors"] += 1
    return IngestResponse(accepted=0, failed=1, event_ids=[])


@router.post(
    "/telemetry/events/batch",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Bulk ingest telemetry events (max 1000)",
)
async def ingest_batch(body: BatchIngest) -> IngestResponse:
    """
    Bulk endpoint for log shippers (Filebeat, Fluentd, Vector).
    Indexes the batch together and acknowledges events delivered to detection.
    """
    _stats["total_received"] += len(body.events)
    es_url = await _get_es_client()

    accepted_ids: list[str] = []
    indexed = 0
    indexed_ids: set[str] = set()

    # Normalize all events
    normalized_events = []
    for event in body.events:
        try:
            normalized = normalizer.normalize(event.payload, event.source_type)
            if event.asset_id:
                normalized["asset_id"] = event.asset_id
            normalized_events.append(normalized)
        except Exception as e:
            logger.warning("normalization_failed", error=str(e))

    # Bulk index to Elasticsearch using _bulk API
    if normalized_events:
        # Build NDJSON bulk body
        bulk_lines = []
        for event in normalized_events:
            index = _event_index(event)
            bulk_lines.append(
                f'{{"index":{{"_index":"{index}","_id":"{event["event_id"]}"}}}}'
            )
            bulk_lines.append(json.dumps(event, default=str))
        bulk_body = "\n".join(bulk_lines) + "\n"

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{es_url}/_bulk",
                    content=bulk_body,
                    headers={"Content-Type": "application/x-ndjson"},
                )
                if resp.status_code == 200:
                    result = resp.json()
                    for item in result.get("items", []):
                        idx = item.get("index", {})
                        if idx.get("status") in (200, 201):
                            indexed += 1
                            if idx.get("_id"):
                                indexed_ids.add(idx["_id"])
        except Exception as e:
            logger.error("bulk_index_failed", error=str(e))
        for event in normalized_events:
            if event["source_type"] == "application" and event["event_id"] not in indexed_ids:
                continue
            if await _publish_to_kafka(event):
                accepted_ids.append(event["event_id"])

    failed = len(body.events) - len(accepted_ids)
    _stats["total_indexed"] += indexed
    _stats["total_index_errors"] += len(normalized_events) - indexed
    _stats["total_errors"] += failed

    logger.info(
        "batch_ingested",
        accepted=len(accepted_ids),
        failed=failed,
        total=len(body.events),
    )

    return IngestResponse(
        accepted=len(accepted_ids),
        failed=failed,
        event_ids=accepted_ids,
    )


@router.get(
    "/telemetry/stats",
    summary="Ingestion statistics",
)
async def get_stats() -> dict:
    """Return running ingestion counters."""
    return {
        **_stats,
        "uptime_since": datetime.now(timezone.utc).isoformat(),
    }


@router.get(
    "/telemetry/search",
    summary="Search events in Elasticsearch",
)
async def search_events(
    asset_ip: str | None = None,
    event_type: str | None = None,
    hours: int = 24,
    size: int = 100,
    asset_id: str | None = None,
    category: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_-]{0,63}$")] = None,
    simulation_run_id: UUID4 | None = None,
) -> dict:
    """
    Simple event search — used by the investigation service and frontend.
    For complex queries, use Kibana or direct Elasticsearch access.
    """
    from app.config import get_settings
    settings = get_settings()

    must_clauses = []
    if asset_ip:
        must_clauses.append({"term": {"asset_ip": asset_ip}})
    if asset_id:
        must_clauses.append({"term": {"asset_id": asset_id}})
    if event_type:
        must_clauses.append({"term": {"event_type": event_type}})
    if category:
        must_clauses.append({"bool": {"should": [
            {"term": {"category": category}}, {"term": {"category.keyword": category}},
        ], "minimum_should_match": 1}})
    if simulation_run_id:
        key = str(simulation_run_id)
        must_clauses.append({"bool": {"should": [
            {"term": {"simulation_run_id": key}}, {"term": {"simulation_run_id.keyword": key}},
        ], "minimum_should_match": 1}})

    must_clauses.append({
        "range": {
            "@timestamp": {
                "gte": f"now-{hours}h",
                "lte": "now",
            }
        }
    })

    query = {
        "query": {"bool": {"must": must_clauses}},
        "sort": [{"@timestamp": {"order": "desc"}}],
        "size": min(size, 1000),
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{settings.elasticsearch_url}/aegis-events-*/_search",
                json=query,
            )
            if resp.status_code == 200:
                data = resp.json()
                hits = data.get("hits", {})
                return {
                    "total": hits.get("total", {}).get("value", 0),
                    "events": [h["_source"] for h in hits.get("hits", [])],
                }
            if resp.status_code == 404 and resp.json().get("error", {}).get("type") == "index_not_found_exception":
                return {"total": 0, "events": []}
    except Exception as e:
        logger.error("search_failed", error=str(e))

    if event_type == "application":
        raise HTTPException(status_code=503, detail="Application event search is temporarily unavailable")
    return {"total": 0, "events": []}
