import pytest
from unittest.mock import AsyncMock, patch

from app.clients.abusech_client import AbuseChClient


@pytest.mark.asyncio
async def test_fetch_feodo_ips_success():
    client = AbuseChClient()
    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.json = lambda: [
        {"ip_address": "5.6.7.8", "malware": "Dridex", "port": 443, "status": "online"}
    ]

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=mock_resp)):
        result = await client.fetch_feodo_ips()

    assert len(result) == 1
    assert result[0]["value"] == "5.6.7.8"
    assert result[0]["source"] == "abusech_feodo"
    assert result[0]["ioc_type"] == "ip"


@pytest.mark.asyncio
async def test_fetch_feodo_ips_http_error_returns_empty():
    client = AbuseChClient()
    with patch("httpx.AsyncClient.get", new=AsyncMock(side_effect=Exception("boom"))):
        result = await client.fetch_feodo_ips()
    assert result == []


@pytest.mark.asyncio
async def test_fetch_urlhaus_recent_no_key_returns_empty():
    client = AbuseChClient(auth_key="")
    result = await client.fetch_urlhaus_recent()
    assert result == []


@pytest.mark.asyncio
async def test_fetch_urlhaus_recent_ip_host_classified_as_ip():
    client = AbuseChClient(auth_key="fake-key")
    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.json = lambda: {
        "query_status": "ok",
        "urls": [
            {
                "url": "http://39.86.128.16:42483/i",
                "host": "39.86.128.16",
                "threat": "malware_download",
                "tags": [],
                "id": "u2",
            }
        ],
    }

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=mock_resp)):
        result = await client.fetch_urlhaus_recent()

    host_entry = next(r for r in result if r["value"] == "39.86.128.16" and r["ioc_type"] != "url")
    assert host_entry["ioc_type"] == "ip"


@pytest.mark.asyncio
async def test_fetch_urlhaus_recent_success():
    client = AbuseChClient(auth_key="fake-key")
    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.json = lambda: {
        "query_status": "ok",
        "urls": [
            {
                "url": "http://evil.example.com/payload.exe",
                "host": "evil.example.com",
                "threat": "malware_download",
                "tags": ["exe"],
                "id": "u1",
            }
        ],
    }

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=mock_resp)):
        result = await client.fetch_urlhaus_recent()

    # one URL entry + one derived domain entry
    assert len(result) == 2
    types = {r["ioc_type"] for r in result}
    assert types == {"url", "domain"}


@pytest.mark.asyncio
async def test_fetch_urlhaus_recent_bad_status_returns_empty():
    client = AbuseChClient(auth_key="fake-key")
    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.json = lambda: {"query_status": "no_results"}

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=mock_resp)):
        result = await client.fetch_urlhaus_recent()

    assert result == []


@pytest.mark.asyncio
async def test_fetch_all_combines_sources():
    client = AbuseChClient()
    with patch.object(client, "fetch_feodo_ips", new=AsyncMock(return_value=[{"a": 1}])), \
         patch.object(client, "fetch_urlhaus_recent", new=AsyncMock(return_value=[{"b": 2}])):
        result = await client.fetch_all()
    assert result == [{"a": 1}, {"b": 2}]