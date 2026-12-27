"""
Aegis AI — Milestone 8: AI Copilot
Service runs on port 8008.
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.database import engine, Base
from app.api import copilot

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("AI Copilot PostgreSQL tables ready")
    yield
    await engine.dispose()
    logger.info("AI Copilot service shut down")


app = FastAPI(
    title="Aegis AI — Copilot Service",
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

app.include_router(copilot.router, prefix="/api/v1/copilot", tags=["copilot"])


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "ai-copilot"}
