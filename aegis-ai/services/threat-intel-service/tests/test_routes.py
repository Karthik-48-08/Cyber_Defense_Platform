from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.database import get_db

test_app = FastAPI()
test_app.include_router(router)


async def _override_get_db():
    yield AsyncMock()


test_app.dependency_overrides[get_db] = _override_get_db
client = TestClient(test_app)


def test_lookup_requires_exactly_one_param():
    resp = client.get("/api/v1/intel/lookup")
    assert resp.status_code == 400

    resp = client.get("/api/v1/intel/lookup?ip=1.2.3.4&domain=evil.com")
    assert resp.status_code == 400


def test_lookup_ip_returns_matches():
    fake_matches = [
        {
            "ioc_id": "id1", "ioc_type": "ip", "value": "1.2.3.4", "source": "otx",
            "threat_type": "botnet", "confidence": 0.8, "tags": [],
            "first_seen": "2026-01-01T00:00:00+00:00", "last_seen": "2026-01-01T00:00:00+00:00",
        }
    ]
    with patch("app.api.routes.enrichment.lookup_ioc", new=AsyncMock(return_value=(fake_matches, False))):
        resp = client.get("/api/v1/intel/lookup?ip=1.2.3.4")

    assert resp.status_code == 200
    body = resp.json()
    assert body["is_malicious"] is True
    assert body["match_count"] == 1


def test_lookup_clean_ip_not_malicious():
    with patch("app.api.routes.enrichment.lookup_ioc", new=AsyncMock(return_value=([], True))):
        resp = client.get("/api/v1/intel/lookup?ip=8.8.8.8")

    assert resp.status_code == 200
    assert resp.json()["is_malicious"] is False


def test_enrich_alert_endpoint():
    fake_result = {"alert_id": "a1", "match_count": 0, "matches": [], "enriched": True}
    with patch("app.api.routes.enrichment.enrich_alert", new=AsyncMock(return_value=fake_result)):
        resp = client.get("/api/v1/intel/alerts/a1/enrich")

    assert resp.status_code == 200
    assert resp.json()["alert_id"] == "a1"


def test_stats_endpoint():
    class FakeRow:
        def __init__(self, key, count):
            self.key = key
            self.count = count

    mock_db = AsyncMock()

    total_result = AsyncMock()
    total_result.scalar_one = lambda: 42

    by_source_result = AsyncMock()
    by_source_result.all = lambda: []

    by_type_result = AsyncMock()
    by_type_result.all = lambda: []

    mock_db.execute = AsyncMock(side_effect=[total_result, by_source_result, by_type_result])

    async def _override():
        yield mock_db

    test_app.dependency_overrides[get_db] = _override
    resp = client.get("/api/v1/intel/stats")
    test_app.dependency_overrides[get_db] = _override_get_db

    assert resp.status_code == 200
    assert resp.json()["total_iocs"] == 42
