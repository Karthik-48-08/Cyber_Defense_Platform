"""
Aegis AI — Agent Orchestrator (port 8005)
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import kafka
from app.api.routes import router
from app.api.investigations import router as investigation_router
from app.config import get_settings
from app.database import create_tables
from app.graph.evidence import identifier
from app.investigations import enqueue, investigation_worker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)

_consumer_task: asyncio.Task | None = None


async def _incident_consumer() -> None:
    """
    Kafka consumer loop — reads from aegis.incidents.created and runs the pipeline.
    Runs without Kafka (logs warning and exits gracefully).
    """
    settings = get_settings()
    consumer = None
    try:
        from aiokafka import AIOKafkaConsumer  # type: ignore

        consumer = AIOKafkaConsumer(
            "aegis.incidents.created",
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id="agent-orchestrator-group",
            auto_offset_reset="latest",
            enable_auto_commit=False,
            value_deserializer=lambda v: json.loads(v.decode("utf-8")),
        )
        await consumer.start()
        logger.info("Kafka consumer started on aegis.incidents.created")

        from aiokafka import TopicPartition
        from app.api.routes import _run_and_store
        from app.database import _get_session_factory

        factory = _get_session_factory()
        async for msg in consumer:
            incident: dict[str, Any] = msg.value if isinstance(msg.value, dict) else {}
            incident_id = identifier(incident.get("incident_id") or incident.get("id"))
            if incident_id:
                while True:
                    try:
                        async with factory() as db:
                            if incident.get("application_ids") or incident.get("simulation_run_id"):
                                await enqueue(db, incident_id)
                            else:
                                await _run_and_store(incident, db)
                        break
                    except Exception:
                        logger.warning("Incident delivery could not be stored; retrying")
                        await asyncio.sleep(2)
            await consumer.commit({TopicPartition(msg.topic, msg.partition): msg.offset + 1})
    except Exception as exc:
        logger.warning(
            "Kafka consumer failed to start (%s) — running without Kafka consumer.",
            exc,
        )
    finally:
        if consumer:
            await consumer.stop()


async def _maintain_consumer() -> None:
    while True:
        try:
            await _incident_consumer()
        except Exception:
            logger.warning("Incident consumer lost its connection; retrying")
        await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _consumer_task

    settings = get_settings()

    # Initialise DB
    try:
        await create_tables()
        logger.info("Database tables created/verified")
    except Exception as exc:
        logger.warning("DB init failed (%s) — will retry on first request", exc)

    # Initialise Kafka producer
    await kafka.init_kafka(settings.kafka_bootstrap_servers)

    # Start Kafka consumer in background
    _consumer_task = asyncio.create_task(_maintain_consumer())
    worker = asyncio.create_task(investigation_worker())

    yield

    # Shutdown
    for task in (_consumer_task, worker):
        if task and not task.done():
            task.cancel()
    await asyncio.gather(_consumer_task, worker, return_exceptions=True)

    await kafka.close_kafka()
    logger.info("Agent Orchestrator shut down cleanly")


app = FastAPI(
    title="Aegis AI — Agent Orchestrator",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, tags=["agent-orchestrator"])
app.include_router(investigation_router, tags=["investigations"])


@app.get("/")
async def root():
    return {
        "service": "agent-orchestrator",
        "version": "1.0.0",
        "docs": "/docs",
    }
