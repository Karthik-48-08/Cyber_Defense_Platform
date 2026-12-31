"""
Aegis AI — Telemetry Collector Service
Accepts logs from agents, syslog forwarders, and cloud sources.
Normalizes them into a common schema and indexes to Elasticsearch.
Also publishes to Kafka for real-time detection.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

from app.normalizer import EventNormalizer, normalizer

import sys
sys.path.insert(0, "/shared/python")
from aegis_common.logging import configure_logging, get_logger
from aegis_common.models import HealthResponse

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------

def create_app() -> FastAPI:
    from app.config import get_settings
    settings = get_settings()
    configure_logging(settings.service_name, settings.log_level, settings.environment)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from app.kafka_client import close_producer

        logger.info("telemetry_collector_starting")
        # Initialize Elasticsearch index templates on startup
        await _setup_elasticsearch(settings)
        try:
            yield
        finally:
            await close_producer()
            logger.info("telemetry_collector_stopped")

    app = FastAPI(
        title="Aegis AI — Telemetry Collector",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    Instrumentator().instrument(app).expose(app, endpoint="/metrics")

    from app.routers.telemetry import router as telemetry_router
    app.include_router(telemetry_router, prefix="/api/v1")

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="healthy",
            service=settings.service_name,
            version="0.1.0",
            environment=settings.environment,
        )

    return app


async def _setup_elasticsearch(settings) -> None:
    """Create Elasticsearch index template for aegis-events-* on startup."""
    try:
        import httpx
        template = {
            "index_patterns": ["aegis-events-*"],
            "template": {
                "settings": {
                    "number_of_shards": 1,
                    "number_of_replicas": 0,
                    "index.lifecycle.name": "aegis-events-policy",
                },
                "mappings": {
                    "properties": {
                        "@timestamp": {"type": "date"},
                        "event_id": {"type": "keyword"},
                        "asset_id": {"type": "keyword"},
                        "asset_ip": {"type": "ip"},
                        "asset_hostname": {"type": "keyword"},
                        "event_type": {"type": "keyword"},
                        "application_id": {"type": "keyword"},
                        "environment": {"type": "keyword"},
                        "occurrence_id": {"type": "keyword"},
                        "simulation_run_id": {"type": "keyword"},
                        "features": {"properties": {
                            "request_count": {"type": "integer"}, "record_count": {"type": "integer"},
                        }},
                        "category": {"type": "keyword"},
                        "operation": {"type": "keyword"},
                        "outcome": {"type": "keyword"},
                        "source_type": {"type": "keyword"},
                        "tags": {"type": "keyword"},
                        "raw_log": {"type": "text"},
                        "network": {
                            "properties": {
                                "src_ip": {"type": "ip"},
                                "dst_ip": {"type": "ip"},
                                "src_port": {"type": "integer"},
                                "dst_port": {"type": "integer"},
                                "protocol": {"type": "keyword"},
                            }
                        },
                        "process": {
                            "properties": {
                                "pid": {"type": "integer"},
                                "name": {"type": "keyword"},
                                "command_line": {"type": "text"},
                                "hash_sha256": {"type": "keyword"},
                            }
                        },
                        "user": {
                            "properties": {
                                "name": {"type": "keyword"},
                                "domain": {"type": "keyword"},
                            }
                        },
                    }
                },
            },
        }
        async with httpx.AsyncClient() as client:
            resp = await client.put(
                f"{settings.elasticsearch_url}/_index_template/aegis-events",
                json=template,
                timeout=10,
            )
            if resp.status_code in (200, 201):
                logger.info("elasticsearch_template_created")
            else:
                logger.warning("elasticsearch_template_warning", status=resp.status_code)
    except Exception as e:
        logger.warning("elasticsearch_setup_skipped", error=str(e))


app = create_app()
