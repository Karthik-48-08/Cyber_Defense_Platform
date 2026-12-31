"""Kafka producer singleton for telemetry-collector."""
from __future__ import annotations
import asyncio
import sys
sys.path.insert(0, "/shared/python")
from aegis_common.kafka import AegisProducer
from app.config import get_settings

settings = get_settings()
_producer: AegisProducer | None = None
_producer_lock = asyncio.Lock()


async def get_producer() -> AegisProducer:
    global _producer
    async with _producer_lock:
        if _producer is None:
            producer = AegisProducer(bootstrap_servers=settings.kafka_servers_list)
            try:
                _producer = await producer.__aenter__()
            except BaseException:
                await producer.__aexit__(None, None, None)
                raise
        return _producer


async def close_producer() -> None:
    global _producer
    async with _producer_lock:
        if _producer is not None:
            producer, _producer = _producer, None
            await producer.__aexit__(None, None, None)
