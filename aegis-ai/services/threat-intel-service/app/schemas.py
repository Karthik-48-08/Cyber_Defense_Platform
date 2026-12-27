from datetime import datetime
from pydantic import BaseModel, ConfigDict


class IOCOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ioc_id: str
    ioc_type: str
    value: str
    source: str
    threat_type: str | None = None
    confidence: float
    tags: list | None = None
    first_seen: datetime
    last_seen: datetime


class LookupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    query: str
    is_malicious: bool
    match_count: int
    matches: list[IOCOut] = []
    cache_hit: bool = False


class EnrichResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    alert_id: str
    match_count: int
    matches: list[IOCOut] = []
    enriched: bool


class IntelStats(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total_iocs: int
    by_source: dict[str, int]
    by_type: dict[str, int]
    last_poll_at: datetime | None = None
