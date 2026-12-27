import pytest
from unittest.mock import AsyncMock, patch

from app.clients.otx_client import OTXClient


@pytest.mark.asyncio
async def test_get_indicator_reputation_no_key_returns_none():
    client = OTXClient(api_key="")
    result = await client.get_indicator_reputation("IPv4", "1.2.3.4")
    assert result is None


@pytest.mark.asyncio
async def test_get_indicator_reputation_success():
    client = OTXClient(api_key="fake-key")
    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.json = lambda: {"pulse_info": {"count": 3}}

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=mock_resp)):
        result = await client.get_indicator_reputation("IPv4", "1.2.3.4")

    assert result == {"pulse_info": {"count": 3}}


@pytest.mark.asyncio
async def test_get_indicator_reputation_http_error_returns_none():
    client = OTXClient(api_key="fake-key")
    with patch("httpx.AsyncClient.get", new=AsyncMock(side_effect=Exception("boom"))):
        result = await client.get_indicator_reputation("IPv4", "1.2.3.4")
    assert result is None


@pytest.mark.asyncio
async def test_fetch_subscribed_pulses_no_key_returns_empty():
    client = OTXClient(api_key="")
    result = await client.fetch_subscribed_pulses()
    assert result == []


def test_extract_iocs_from_pulses():
    pulses = [
        {
            "id": "p1",
            "name": "Fake Malware Campaign",
            "tags": ["botnet"],
            "indicators": [
                {"type": "IPv4", "indicator": "1.2.3.4"},
                {"type": "domain", "indicator": "evil.example.com"},
                {"type": "UnsupportedType", "indicator": "ignored"},
            ],
        }
    ]
    iocs = OTXClient.extract_iocs_from_pulses(pulses)
    assert len(iocs) == 2
    values = {i["value"] for i in iocs}
    assert values == {"1.2.3.4", "evil.example.com"}
    assert all(i["source"] == "otx" for i in iocs)
