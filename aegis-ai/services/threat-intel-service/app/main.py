import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as intel_router
from app.config import settings
from app.database import engine, Base
from app.services.poller import poller_loop

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_poller_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    global _poller_task
    _poller_task = asyncio.create_task(poller_loop())
    logger.info("Threat Intel Service started — polling every %ss", settings.POLL_INTERVAL_SECONDS)

    yield

    if _poller_task:
        _poller_task.cancel()


app = FastAPI(title="Aegis AI — Threat Intelligence Feed", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(intel_router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": settings.SERVICE_NAME}
