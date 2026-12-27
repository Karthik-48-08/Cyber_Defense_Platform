import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Float, DateTime, Text, Integer, Index
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


class IOCType(str, enum.Enum):
    IP = "ip"
    DOMAIN = "domain"
    HASH = "hash"
    URL = "url"


class IOCSource(str, enum.Enum):
    OTX = "otx"
    ABUSECH_FEODO = "abusech_feodo"
    ABUSECH_URLHAUS = "abusech_urlhaus"


class IOCRecord(Base):
    __tablename__ = "ioc_records"

    ioc_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    ioc_type: Mapped[IOCType] = mapped_column(SAEnum(IOCType), nullable=False)
    value: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    source: Mapped[IOCSource] = mapped_column(SAEnum(IOCSource), nullable=False)
    threat_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    tags: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    extra_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # NEVER "metadata"

    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    __table_args__ = (
        Index("ix_ioc_value_type", "value", "ioc_type", unique=False),
    )


class EnrichmentLog(Base):
    """Records which alerts were enriched with which IOC matches."""

    __tablename__ = "enrichment_logs"

    log_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    alert_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    matched_iocs: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    match_count: Mapped[int] = mapped_column(Integer, default=0)
    extra_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)