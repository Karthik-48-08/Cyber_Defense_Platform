from unittest.mock import AsyncMock, patch

import pytest

from app.services import poller


@pytest.mark.asyncio
async def test_run_poll_cycle_writes_combined_iocs():
    fake_pulses = [{"id": "p1", "name": "n", "tags": [], "indicators": [
        {"type": "IPv4", "indicator": "1.1.1.1"}
    ]}]
    fake_abusech = [{"ioc_type": "ip", "value": "2.2.2.2", "source": "abusech_feodo"}]

    mock_session = AsyncMock()
    mock_session_cm = AsyncMock()
    mock_session_cm.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session_cm.__aexit__ = AsyncMock(return_value=False)

    with patch("app.services.poller.OTXClient.fetch_subscribed_pulses", new=AsyncMock(return_value=fake_pulses)), \
         patch("app.services.poller.AbuseChClient.fetch_all", new=AsyncMock(return_value=fake_abusech)), \
         patch("app.services.poller.AsyncSessionLocal", return_value=mock_session_cm), \
         patch("app.services.poller.upsert_iocs", new=AsyncMock(return_value=2)) as mock_upsert:
        written = await poller.run_poll_cycle()

    assert written == 2
    mock_upsert.assert_awaited_once()
    assert poller.last_poll_at is not None


@pytest.mark.asyncio
async def test_run_poll_cycle_no_iocs_skips_db():
    with patch("app.services.poller.OTXClient.fetch_subscribed_pulses", new=AsyncMock(return_value=[])), \
         patch("app.services.poller.AbuseChClient.fetch_all", new=AsyncMock(return_value=[])), \
         patch("app.services.poller.upsert_iocs", new=AsyncMock()) as mock_upsert:
        written = await poller.run_poll_cycle()

    assert written == 0
    mock_upsert.assert_not_called()
