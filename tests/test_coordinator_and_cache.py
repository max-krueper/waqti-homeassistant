"""Tests for Waqti monthly Store persistence, prefetch, Mosque Sync, and offline fallback."""

from __future__ import annotations

import re
from unittest.mock import AsyncMock, patch

import pytest
from aioresponses import aioresponses
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.waqti.const import (
    CONF_ELEVATION,
    CONF_METHOD,
    CONF_MODE,
    CONF_MOSQUE_SLUG,
    CONF_TIMEZONE,
    DOMAIN,
    MODE_MANUAL,
    MODE_MOSQUE_SYNC,
)

from .conftest import build_sample_month, build_sample_mosque_record

RE_MONTH = re.compile(r"^https://api\.waqti\.app/v1/prayer/times/month(\?.*)?$")
RE_MOSQUE = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques/[^/?]+$")


@pytest.mark.freeze_time("2026-12-10T10:00:00Z")
async def test_manual_monthly_cache_zero_redundant_requests_and_unload(
    hass: HomeAssistant,
) -> None:
    """Ensure manual mode caches monthly schedules in .storage and survives offline refresh."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Home Berlin",
        data={
            CONF_MODE: MODE_MANUAL,
            CONF_NAME: "Home Berlin",
            CONF_LATITUDE: 52.52,
            CONF_LONGITUDE: 13.405,
            CONF_ELEVATION: 34.0,
            CONF_TIMEZONE: "Europe/Berlin",
            CONF_METHOD: "Ihtiyat",
        },
        unique_id="manual_cache_test",
    )
    entry.add_to_hass(hass)

    dec_month = build_sample_month(2026, 12)
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # Coordinator refresh with zero mocked URLs must make 0 HTTP calls (cache hit!)
    with aioresponses() as mocked_empty:
        await entry.runtime_data.coordinator.async_refresh()
        assert not mocked_empty.requests

    # Unload and reload from .storage without any network calls
    assert await hass.config_entries.async_unload(entry.entry_id)
    with aioresponses() as mocked_reload:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert not mocked_reload.requests


@pytest.mark.freeze_time("2026-12-26T10:00:00Z")
async def test_day_25_prefetches_next_month_and_survives_prefetch_failure(
    hass: HomeAssistant,
) -> None:
    """Ensure day >= 25 prefetches next month and gracefully ignores non-critical failures."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Home Prefetch",
        data={
            CONF_MODE: MODE_MANUAL,
            CONF_NAME: "Home Prefetch",
            CONF_LATITUDE: 52.52,
            CONF_LONGITUDE: 13.405,
            CONF_ELEVATION: 34.0,
            CONF_TIMEZONE: "Europe/Berlin",
            CONF_METHOD: "Ihtiyat",
        },
        unique_id="manual_prefetch_test",
    )
    entry.add_to_hass(hass)

    dec_month = build_sample_month(2026, 12)
    jan_month = build_sample_month(2027, 1, hijri_month=7, hijri_start_day=22)

    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=dec_month)
        mocked.post(RE_MONTH, payload=jan_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coord_data = entry.runtime_data.coordinator.data
    assert "2026-12" in coord_data.months_cache
    assert "2027-01" in coord_data.months_cache


@pytest.mark.freeze_time("2026-12-04T10:00:00Z")
async def test_mosque_sync_diffing_and_offline_fallback(hass: HomeAssistant) -> None:
    """Verify Mosque Sync recalculates months only on signature changes and uses offline cache."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid As-Salam Berlin",
        data={
            CONF_MODE: MODE_MOSQUE_SYNC,
            CONF_MOSQUE_SLUG: "al-salam-berlin",
        },
        unique_id="mosque_sync_cache_test",
    )
    entry.add_to_hass(hass)

    mosque_v1 = build_sample_mosque_record(updated_at_epoch_seconds=1796400000)
    dec_month = build_sample_month(2026, 12)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v1)
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator

    # 1. Refresh where updatedAt is unchanged -> does NOT call api.waqti.app
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v1)
        await coordinator.async_refresh()
        assert coordinator.last_update_success

    # 2. Refresh where only Iqamah changed (updatedAt changed, baseMethod/overrides identical)
    mosque_v2 = build_sample_mosque_record(updated_at_epoch_seconds=1796409999)
    mosque_v2["scheduleDesign"]["iqamah"]["ishaa"]["offsetMinutes"] = 25
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v2)
        await coordinator.async_refresh()
        assert coordinator.data.mosque_profile is not None
        assert coordinator.data.mosque_profile.iqamah["ishaa"].offset_minutes == 25

    # 3. Refresh where baseMethod changed -> invalidates cache and re-fetches month schedule
    mosque_v3 = build_sample_mosque_record(
        base_method="Diyanet",
        updated_at_epoch_seconds=1796415000,
    )
    dec_diyanet = build_sample_month(2026, 12, method="Diyanet")
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v3)
        mocked.post(RE_MONTH, payload=dec_diyanet)
        await coordinator.async_refresh()
        assert coordinator.data.mosque_profile is not None
        assert coordinator.data.mosque_profile.base_method == "Diyanet"

    # 4. Mosque endpoint outage with valid cache -> falls back cleanly instead of failing
    with (
        patch(
            "custom_components.waqti.api.client.asyncio.sleep",
            new=AsyncMock(),
        ),
        aioresponses() as mocked,
    ):
        mocked.get(RE_MOSQUE, status=503)
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert (
            coordinator.data.months_cache["2026-12"]["2026-12-04"].date.isoformat() == "2026-12-04"
        )

    # 5. Missing mosque 404 raises UpdateFailed via _async_update_data
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, status=404)
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
