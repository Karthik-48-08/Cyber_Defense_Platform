from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import enrichment
from app.services.enrichment import _extract_candidates, upsert_iocs, lookup_ioc, enrich_alert


def test_extract_candidates_finds_ip_and_hash():
    alert = {
        "evidence": "Connection from 10.0.0.5 to C2 with hash "
                     "44d88612fea8a8f36de82e1278abb02f seen"
    }
    candidates = _extract_candidates(alert)
    types = {c[0] for c in candidates}
    assert "ip" in types
    assert "hash" in types


def test_extract_candidates_empty_evidence():
    assert _extract_candidates({}) == []


@pytest.mark.asyncio
async def test_upsert_iocs_inserts_new_record():
    mock_db = AsyncMock()
    mock_execute_result = MagicMock()
    mock_execute_result.scalar_one_or_none.return_value = None
    mock_db.execute = AsyncMock(return_value=mock_execute_result)

    iocs = [
        {
            "ioc_type": "ip",
            "value": "1.2.3.4",
            "source": "abusech_feodo",
            "threat_type": "Dridex",
            "confidence": 0.9,
        }
    ]
    written = await upsert_iocs(mock_db, iocs)

    assert written == 1
    mock_db.add.assert_called_once()
    mock_db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_upsert_iocs_skips_invalid_enum_values():
    mock_db = AsyncMock()
    iocs = [{"ioc_type": "not_a_type", "value": "x", "source": "otx"}]
    written = await upsert_iocs(mock_db, iocs)
    assert written == 0
    mock_db.add.assert_not_called()


@pytest.mark.asyncio
async def test_lookup_ioc_cache_hit_skips_db():
    mock_db = AsyncMock()
    with patch("app.services.enrichment.cache_get", new=AsyncMock(return_value=[{"value": "1.2.3.4"}])):
        matches, cache_hit = await lookup_ioc(mock_db, "ip", "1.2.3.4")

    assert cache_hit is True
    assert matches == [{"value": "1.2.3.4"}]
    mock_db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_lookup_ioc_cache_miss_queries_db():
    mock_db = AsyncMock()
    mock_row = MagicMock()
    mock_row.ioc_id = "id1"
    mock_row.ioc_type.value = "ip"
    mock_row.value = "1.2.3.4"
    mock_row.source.value = "otx"
    mock_row.threat_type = "botnet"
    mock_row.confidence = 0.8
    mock_row.tags = []
    mock_row.first_seen.isoformat.return_value = "2026-01-01T00:00:00+00:00"
    mock_row.last_seen.isoformat.return_value = "2026-01-01T00:00:00+00:00"

    result = MagicMock()
    result.scalars.return_value.all.return_value = [mock_row]
    mock_db.execute = AsyncMock(return_value=result)

    with patch("app.services.enrichment.cache_get", new=AsyncMock(return_value=None)), \
         patch("app.services.enrichment.cache_set", new=AsyncMock()) as mock_set:
        matches, cache_hit = await lookup_ioc(mock_db, "ip", "1.2.3.4")

    assert cache_hit is False
    assert len(matches) == 1
    assert matches[0]["value"] == "1.2.3.4"
    mock_set.assert_awaited_once()


@pytest.mark.asyncio
async def test_enrich_alert_no_alert_found():
    mock_db = AsyncMock()
    with patch("app.services.enrichment._fetch_alert", new=AsyncMock(return_value=None)):
        result = await enrich_alert(mock_db, "alert-123")

    assert result["enriched"] is False
    assert result["match_count"] == 0
    mock_db.add.assert_called_once()
    mock_db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_enrich_alert_matches_candidates():
    mock_db = AsyncMock()
    fake_alert = {"evidence": "traffic to 9.9.9.9"}

    with patch("app.services.enrichment._fetch_alert", new=AsyncMock(return_value=fake_alert)), \
         patch("app.services.enrichment.lookup_ioc", new=AsyncMock(return_value=([{"value": "9.9.9.9"}], False))):
        result = await enrich_alert(mock_db, "alert-456")

    assert result["enriched"] is True
    assert result["match_count"] == 1
