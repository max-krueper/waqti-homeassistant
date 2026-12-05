"""Resilience, chaos, and production-guardrail tests for the Waqti integration."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from aioresponses import aioresponses
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.waqti.api import (
    DailyPrayerTimes,
    DailyTableOverride,
    IqamahRule,
    WaqtiApiClient,
    WaqtiConnectionError,
    WaqtiValidationError,
    apply_daily_override,
    compute_iqamah_datetime,
    local_hhmm_to_utc,
)
from custom_components.waqti.const import (
    ATTR_ENTRY_ID,
    CONF_ELEVATION,
    CONF_METHOD,
    CONF_MODE,
    CONF_MOSQUE_SLUG,
    CONF_TIMEZONE,
    DOMAIN,
    EVENT_TYPE_EID_SALAH,
    EVENT_TYPE_EID_TAKBIRAT,
    EVENT_WAQTI,
    MODE_MANUAL,
    MODE_MOSQUE_SYNC,
    SERVICE_REFRESH_SCHEDULE,
)
from custom_components.waqti.coordinator import WaqtiDataUpdateCoordinator, resolve_zoneinfo

from .conftest import _zoned_event, build_sample_month, build_sample_mosque_record

RE_DAY = re.compile(r"^https://api\.waqti\.app/v1/prayer/times(\?.*)?$")
RE_MONTH = re.compile(r"^https://api\.waqti\.app/v1/prayer/times/month(\?.*)?$")
RE_MOSQUE = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques/[^/?]+$")
RE_SEARCH = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques(\?.*)?$")


@pytest.mark.freeze_time("2026-12-04T04:30:00Z")
async def test_stale_events_suppressed_after_clock_jump_or_outage(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify missed Adhan/Iqamah events >90s old never fire late after host resume."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid Resilience",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_stale_guardrail_test",
    )
    entry.add_to_hass(hass)

    mosque_json = build_sample_mosque_record()
    dec_month = build_sample_month(2026, 12, hijri_month=6, hijri_start_day=21)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    captured: list[Event] = []

    @callback
    def _on_waqti(event: Event) -> None:
        captured.append(event)

    hass.bus.async_listen(EVENT_WAQTI, _on_waqti)

    # Simulate a 4-hour power outage / VM suspend across Imsak, Fajr Adhan, Fajr Iqamah, Shuruk
    freezer.move_to(datetime(2026, 12, 4, 8, 30, 0, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    # Zero delayed PA/Adhan events fired, yet state sensors reflect current window
    assert captured == []
    current_win = hass.states.get("sensor.masjid_resilience_current_prayer_window")
    assert current_win is not None
    assert current_win.state == "duha"


async def test_http_transient_retry_and_response_size_cap() -> None:
    """Verify automatic retry on HTTP 503 and rejection of oversized (>2 MiB) payloads."""
    mosque_json = build_sample_mosque_record()
    async with aiohttp.ClientSession() as session:
        client = WaqtiApiClient(
            session=session,
            user_agent="WaqtiTest/0.1.0",
            max_retries=1,
            retry_base_delay=0.01,
        )
        with aioresponses() as mocked:
            # 1. Transient 503 succeeds on automatic retry
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=503,
            )
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                payload=mosque_json,
            )
            profile = await client.async_get_mosque("al-salam-berlin")
            assert profile.slug == "al-salam-berlin"

            # 2. Oversized payload (streaming & Content-Length header) raises WaqtiValidationError
            oversized = '{"pad": "' + ("x" * (2 * 1024 * 1024 + 64)) + '"}'
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                body=oversized,
            )
            with pytest.raises(WaqtiValidationError):
                await client.async_get_mosque("al-salam-berlin")

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                body="{}",
                headers={"Content-Length": str(3 * 1024 * 1024)},
            )
            with pytest.raises(WaqtiValidationError):
                await client.async_get_mosque("al-salam-berlin")

            # 3. Invalid JSON body raises WaqtiValidationError
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                body="{not-json",
            )
            with pytest.raises(WaqtiValidationError):
                await client.async_get_mosque("al-salam-berlin")

            # 4. Retry exhaustion and non-retryable 4xx/5xx raise WaqtiConnectionError
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=503,
            )
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=503,
            )
            with pytest.raises(WaqtiConnectionError):
                await client.async_get_mosque("al-salam-berlin")

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=500,
            )
            with pytest.raises(WaqtiConnectionError):
                await client.async_get_mosque("al-salam-berlin")

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=418,
                body="teapot",
            )
            with pytest.raises(WaqtiConnectionError):
                await client.async_get_mosque("al-salam-berlin")

            # 5. Network ClientConnectionError recovers on retry; repeated TimeoutError raises
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                exception=aiohttp.ClientConnectionError("reset"),
            )
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                payload=mosque_json,
            )
            retried = await client.async_get_mosque("al-salam-berlin")
            assert retried.slug == "al-salam-berlin"

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                exception=TimeoutError(),
            )
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                exception=TimeoutError(),
            )
            with pytest.raises(WaqtiConnectionError):
                await client.async_get_mosque("al-salam-berlin")

            # 6. GET paths and malformed payload validation across endpoints
            dec_month = build_sample_month(2026, 12)
            mocked.get(RE_DAY, payload=dec_month[3])
            day_times = await client.async_get_day_times(
                latitude=52.52,
                longitude=13.405,
                timezone="Europe/Berlin",
                year=2026,
                month=12,
                day=4,
            )
            assert day_times.date == date(2026, 12, 4)

            mocked.post(RE_DAY, payload=dec_month[3])
            day_post = await client.async_get_day_times(
                latitude=52.52,
                longitude=13.405,
                timezone="Europe/Berlin",
                year=2026,
                month=12,
                day=4,
                overrides={"asrMethod": "TwoShadowLength"},
            )
            assert day_post.date == date(2026, 12, 4)

            mocked.get(RE_DAY, payload=["invalid"])
            with pytest.raises(WaqtiValidationError):
                await client.async_get_day_times(
                    latitude=52.52,
                    longitude=13.405,
                    timezone="Europe/Berlin",
                )

            mocked.get(RE_MONTH, payload=dec_month)
            month_times = await client.async_get_month_times(
                latitude=52.52,
                longitude=13.405,
                timezone="Europe/Berlin",
                year=2026,
                month=12,
            )
            assert len(month_times) == 31

            mocked.get(RE_MONTH, payload=[])
            with pytest.raises(WaqtiValidationError):
                await client.async_get_month_times(
                    latitude=52.52,
                    longitude=13.405,
                    timezone="Europe/Berlin",
                    year=2026,
                    month=12,
                )

            mocked.get(RE_SEARCH, payload={"invalid": 1})
            with pytest.raises(WaqtiValidationError):
                await client.async_search_mosques(query="Berlin")

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                payload=[],
            )
            with pytest.raises(WaqtiValidationError):
                await client.async_get_mosque("al-salam-berlin")


@pytest.mark.freeze_time("2026-12-04T10:00:00Z")
async def test_rate_limit_retry_after_and_corrupt_storage_recovery(
    hass: HomeAssistant,
) -> None:
    """Verify 429 Retry-After propagation and self-healing when .storage is corrupt."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Storage Recovery Mosque",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_storage_corrupt_test",
    )
    entry.add_to_hass(hass)

    # Plant corrupt .storage file on disk before first setup (off event loop)
    def _write_corrupt_storage() -> None:
        storage_dir = Path(hass.config.path(".storage"))
        storage_dir.mkdir(parents=True, exist_ok=True)
        (storage_dir / f"{DOMAIN}.{entry.entry_id}").write_bytes(b"\xff\xfe{not-valid-json")

    await hass.async_add_executor_job(_write_corrupt_storage)

    mosque_json = build_sample_mosque_record()
    dec_month = build_sample_month(2026, 12)
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.runtime_data.coordinator.last_update_success is True

    # Test Retry-After propagation on a fresh coordinator with empty cache
    rate_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Rate Limited Mosque",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_rate_limit_retry_after",
    )
    rate_entry.add_to_hass(hass)
    async with aiohttp.ClientSession() as session:
        client = WaqtiApiClient(session=session, user_agent="WaqtiTest/0.1.0", max_retries=0)
        coord = WaqtiDataUpdateCoordinator(hass=hass, entry=rate_entry, client=client)
        with aioresponses() as mocked:
            mocked.get(RE_MOSQUE, status=429, headers={"Retry-After": "75"})
            with pytest.raises(UpdateFailed) as err_info:
                await coord._async_update_data()
            assert err_info.value.retry_after == 75.0


def test_timezone_fallback_and_dst_spring_forward_safety() -> None:
    """Verify invalid timezones fall back safely and DST spring-forward times never crash."""
    assert resolve_zoneinfo("Invalid/NotAZone", "Europe/Berlin") == ZoneInfo("Europe/Berlin")
    assert resolve_zoneinfo("Bad/One", "Bad/Two") == ZoneInfo("UTC")

    # 2027-03-28 02:30 in Europe/Berlin falls inside the spring-forward gap (02:00 -> 03:00)
    spring_utc = local_hhmm_to_utc(date(2027, 3, 28), "02:30", "Europe/Berlin")
    assert spring_utc == datetime(2027, 3, 28, 1, 30, tzinfo=UTC)
    assert local_hhmm_to_utc(date(2027, 3, 28), "12:00", "Bad/Zone") is None


@pytest.mark.freeze_time("2026-12-04T09:00:00Z")
async def test_concurrent_calendar_fetches_deduplicate_http_requests(
    hass: HomeAssistant,
) -> None:
    """Verify asyncio.Lock deduplicates concurrent on-demand Calendar month fetches."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Home Berlin",
        data={
            CONF_MODE: MODE_MANUAL,
            "name": "Home Berlin",
            "latitude": 52.52,
            "longitude": 13.405,
            CONF_ELEVATION: 34.0,
            CONF_TIMEZONE: "Europe/Berlin",
            CONF_METHOD: "Ihtiyat",
        },
        unique_id="manual_cal_lock_test",
    )
    entry.add_to_hass(hass)

    dec_month = build_sample_month(2026, 12)
    apr_month = build_sample_month(2027, 4)

    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # Queue ONLY ONE response for April 2027 and fire 4 simultaneous get_events calls
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=apr_month)
        responses = await asyncio.gather(
            *[
                hass.services.async_call(
                    "calendar",
                    "get_events",
                    {
                        "entity_id": "calendar.home_berlin_prayer_schedule",
                        "start_date_time": "2027-04-02T00:00:00+02:00",
                        "end_date_time": "2027-04-02T23:59:59+02:00",
                    },
                    blocking=True,
                    return_response=True,
                )
                for _ in range(4)
            ]
        )
    assert len(responses) == 4
    for resp in responses:
        cal_resp = cast(dict[str, Any], resp)
        events = cal_resp["calendar.home_berlin_prayer_schedule"]["events"]
        assert len(events) >= 5


@pytest.mark.freeze_time("2026-12-04T10:00:00Z")
async def test_stale_entity_registry_cleanup_repairs_and_refresh_action(
    hass: HomeAssistant,
) -> None:
    """Verify stale cleanup, Repair 404/polar issues, and refresh cooldown enforcement."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid Repairs",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_repairs_cleanup_test",
    )
    entry.add_to_hass(hass)

    mosque_v1 = build_sample_mosque_record(include_logo=True, updated_at_epoch_seconds=100)
    dec_month = build_sample_month(2026, 12)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v1)
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    assert ent_reg.async_get("sensor.masjid_repairs_2nd_jumu_ah_khutbah") is not None
    assert ent_reg.async_get("image.masjid_repairs_mosque_logo") is not None

    # 1. Remove 2nd Jumu'ah shift and logo, then reload -> orphaned entities removed
    mosque_v2 = build_sample_mosque_record(include_logo=False, updated_at_epoch_seconds=200)
    mosque_v2["scheduleDesign"]["jumuahSlots"] = mosque_v2["scheduleDesign"]["jumuahSlots"][:1]

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v2)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert ent_reg.async_get("sensor.masjid_repairs_2nd_jumu_ah_khutbah") is None
    assert ent_reg.async_get("image.masjid_repairs_mosque_logo") is None

    # 2. Manual refresh action succeeds then enforces 30s cooldown
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v2)
        await hass.services.async_call(
            DOMAIN,
            SERVICE_REFRESH_SCHEDULE,
            {ATTR_ENTRY_ID: entry.entry_id},
            blocking=True,
        )

    with pytest.raises(ServiceValidationError) as exc_cd:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_REFRESH_SCHEDULE,
            {ATTR_ENTRY_ID: entry.entry_id},
            blocking=True,
        )
    assert exc_cd.value.translation_key == "refresh_cooldown"

    with pytest.raises(ServiceValidationError) as exc_bad:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_REFRESH_SCHEDULE,
            {ATTR_ENTRY_ID: "does-not-exist"},
            blocking=True,
        )
    assert exc_bad.value.translation_key == "entry_not_loaded"

    # 3. 404 on synced mosque creates Repair issue & error on manual refresh; 200 clears it
    entry.runtime_data.coordinator.last_manual_refresh_monotonic = None
    issue_reg = ir.async_get(hass)
    issue_id = f"mosque_not_found_{entry.entry_id}"

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, status=404)
        with pytest.raises(HomeAssistantError) as exc_fail:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_REFRESH_SCHEDULE,
                {ATTR_ENTRY_ID: entry.entry_id},
                blocking=True,
            )
        assert exc_fail.value.translation_key == "refresh_failed"

    created_issue = issue_reg.async_get_issue(DOMAIN, issue_id)
    assert created_issue is not None
    assert created_issue.severity == ir.IssueSeverity.ERROR

    entry.runtime_data.coordinator.last_manual_refresh_monotonic = None
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v2)
        await hass.services.async_call(
            DOMAIN,
            SERVICE_REFRESH_SCHEDULE,
            {},
            blocking=True,
        )
    assert issue_reg.async_get_issue(DOMAIN, issue_id) is None

    # 4. Polar Invalid core time raises WARNING Repair issue
    polar_month: list[dict[str, Any]] = build_sample_month(2026, 12)
    polar_month[3]["fajr"]["validity"] = "Invalid"
    entry.runtime_data.coordinator._months_cache.clear()
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v2)
        mocked.post(RE_MONTH, payload=polar_month)
        await entry.runtime_data.coordinator.async_refresh()

    polar_issue = issue_reg.async_get_issue(DOMAIN, f"polar_invalid_times_{entry.entry_id}")
    assert polar_issue is not None
    assert polar_issue.severity == ir.IssueSeverity.WARNING


@pytest.mark.freeze_time("2026-12-04T10:00:00Z")
async def test_refresh_service_no_loaded_entries(hass: HomeAssistant) -> None:
    """Verify refresh_schedule raises ServiceValidationError when no entries are loaded."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Unload Test",
        data={
            CONF_MODE: MODE_MANUAL,
            "name": "Unload Test",
            "latitude": 52.52,
            "longitude": 13.405,
            CONF_ELEVATION: 34.0,
            CONF_TIMEZONE: "Europe/Berlin",
            CONF_METHOD: "Ihtiyat",
        },
        unique_id="manual_unload_no_entries",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=build_sample_month(2026, 12))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as exc_none:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_REFRESH_SCHEDULE,
            {},
            blocking=True,
        )
    assert exc_none.value.translation_key == "no_loaded_entries"


@pytest.mark.freeze_time("2026-12-26T10:00:00Z")
async def test_offline_fallback_recovery_cache_sanitization_and_eid_events(
    hass: HomeAssistant,
) -> None:
    """Verify offline fallback/recovery logging, cache sanitization, and Eid event collection."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid Fallback",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_offline_recovery_test",
    )
    entry.add_to_hass(hass)

    mosque_json = build_sample_mosque_record()
    dec_month = build_sample_month(2026, 12)
    jan_month = build_sample_month(2027, 1, hijri_month=7, hijri_start_day=12)

    # Day 26 triggers critical 2026-12 fetch and non-critical 2027-01 prefetch
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, payload=dec_month)
        mocked.post(RE_MONTH, status=429, headers={"Retry-After": "30"})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coord = entry.runtime_data.coordinator
    assert coord.last_update_success is True
    assert coord._offline_logged is True

    # Subsequent healthy refresh restores connection and clears _offline_logged
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, payload=jan_month)
        await coord.async_refresh()

    assert coord.last_update_success is True
    assert coord._offline_logged is False

    # Mosque sync 429 uses cached profile and logs offline state
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, status=429, headers={"Retry-After": "15"})
        await coord.async_refresh()

    assert coord.last_update_success is True
    assert coord._offline_logged is True

    # Non-critical month fetch error (400 -> WaqtiValidationError) falls back gracefully
    coord._offline_logged = False
    coord._months_cache.pop("2027-01", None)
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, status=400, body="bad")
        await coord.async_refresh()

    assert coord.last_update_success is True
    assert coord._offline_logged is True

    # On-demand cache hit & error handling
    cached_dec = await coord.async_ensure_month_cached(2026, 12)
    assert len(cached_dec) == 31
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, status=400, body="bad")
        missing_may = await coord.async_ensure_month_cached(2027, 5)
    assert missing_may == {}

    # Eid takbirat & salah scheduled event generation
    eid_day = DailyPrayerTimes.from_api_dict(build_sample_month(2027, 3)[9])
    eid_events = entry.runtime_data.schedule_engine._collect_events_for_day(eid_day)
    eid_types = {evt.event_type for evt in eid_events}
    assert EVENT_TYPE_EID_TAKBIRAT in eid_types
    assert EVENT_TYPE_EID_SALAH in eid_types

    # Direct coordinator tests for Store exceptions, invalid cache records, and empty-cache failures
    async with aiohttp.ClientSession() as session:
        client = WaqtiApiClient(session=session, user_agent="WaqtiTest/0.1.0", max_retries=0)
        fresh_entry = MockConfigEntry(
            domain=DOMAIN,
            title="Fresh Mosque",
            data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
            unique_id="mosque_fresh_err_test",
        )
        fresh_entry.add_to_hass(hass)
        fresh_coord = WaqtiDataUpdateCoordinator(hass=hass, entry=fresh_entry, client=client)

        with patch.object(fresh_coord._store, "async_load", side_effect=OSError("io error")):
            await fresh_coord.async_load_cache()
        assert fresh_coord._months_cache == {}
        assert fresh_coord._mosque_profile is None

        bad_payload = {
            "config_signature": "sig",
            "mosque_profile": {"invalid": 1},
            "months": {"bad": "x", "2026-12": {"bad": {"date": "nope"}}},
        }
        with patch.object(
            fresh_coord._store,
            "async_load",
            AsyncMock(return_value=bad_payload),
        ):
            await fresh_coord.async_load_cache()
        assert fresh_coord._mosque_profile is None
        assert fresh_coord._months_cache == {}

        with aioresponses() as mocked:
            mocked.get(RE_MOSQUE, status=500)
            with pytest.raises(UpdateFailed):
                await fresh_coord._async_update_data()

        manual_entry = MockConfigEntry(
            domain=DOMAIN,
            title="Manual Error",
            data={
                CONF_MODE: MODE_MANUAL,
                "name": "Manual Error",
                "latitude": 52.52,
                "longitude": 13.405,
                CONF_ELEVATION: 34.0,
                CONF_TIMEZONE: "Europe/Berlin",
                CONF_METHOD: "Ihtiyat",
            },
            unique_id="manual_err_retry_after",
        )
        manual_entry.add_to_hass(hass)
        manual_coord = WaqtiDataUpdateCoordinator(hass=hass, entry=manual_entry, client=client)

        with aioresponses() as mocked:
            mocked.post(RE_MONTH, status=429, headers={"Retry-After": "45"})
            with pytest.raises(UpdateFailed) as err_manual:
                await manual_coord._async_update_data()
            assert err_manual.value.retry_after == 45.0

        with aioresponses() as mocked:
            mocked.post(RE_MONTH, status=400, body="bad")
            with pytest.raises(UpdateFailed):
                await manual_coord._async_update_data()


@pytest.mark.freeze_time("2026-12-04T03:30:00Z")
async def test_door_access_blueprint_custom_fajr_and_friday_all_day(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify door blueprint custom minutes-before-Fajr override and Friday Open All Day."""
    await hass.config.async_set_time_zone("Europe/Berlin")

    def _install_blueprint() -> None:
        src_bp = (
            Path(__file__).resolve().parent.parent
            / "blueprints"
            / "automation"
            / "waqti"
            / "mosque_door_access_control.yaml"
        )
        dest_bp = Path(
            hass.config.path(
                "blueprints",
                "automation",
                "waqti",
                "mosque_door_access_control.yaml",
            )
        )
        dest_bp.parent.mkdir(parents=True, exist_ok=True)
        dest_bp.write_text(src_bp.read_text(encoding="utf-8"), encoding="utf-8")

    await hass.async_add_executor_job(_install_blueprint)

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"mosque_strike": {"name": "Mosque Strike", "initial": False}}},
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid Door Test",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_door_blueprint_e2e",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=build_sample_mosque_record(), repeat=True)
        mocked.post(RE_MONTH, payload=build_sample_month(2026, 12))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert hass.states.get("event.masjid_door_test_prayer_event") is not None
        assert hass.states.get("sensor.masjid_door_test_fajr") is not None

        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": [
                    {
                        "alias": "Mosque Door Control",
                        "use_blueprint": {
                            "path": "waqti/mosque_door_access_control.yaml",
                            "input": {
                                "prayer_event_entity": "event.masjid_door_test_prayer_event",
                                "door_relays": ["input_boolean.mosque_strike"],
                                "daily_prayer_open_event": "pre_adhan",
                                "fajr_morning_mode": "custom_before_fajr",
                                "fajr_reference_sensor": "sensor.masjid_door_test_fajr",
                                "fajr_custom_minutes_before": 35,
                                "fixed_morning_open_time": "05:30:00",
                                "keep_unlocked_friday_all_day": True,
                                "keep_unlocked_dhuhr_to_ishaa": True,
                                "post_iqamah_lock_delay_minutes": 30,
                            },
                        },
                    }
                ]
            },
        )
        await hass.async_block_till_done()

        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "off"

        # 1. Friday 05:08 Berlin (35 min before 05:43 Fajr) -> custom override unlocks doors
        freezer.move_to(datetime(2026, 12, 4, 4, 8, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 2. Friday Fajr Iqamah (07:17 Berlin) + 31 min -> stays OPEN all day on Friday
        freezer.move_to(datetime(2026, 12, 4, 6, 17, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        freezer.move_to(datetime(2026, 12, 4, 6, 48, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 3. Friday Ishaa Iqamah (18:12 Berlin) + 31 min -> auto-locks after Ishaa
        freezer.move_to(datetime(2026, 12, 4, 17, 12, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)
        fri_lock_done = datetime(2026, 12, 4, 17, 43, 0, tzinfo=UTC)
        async_fire_time_changed(hass, fri_lock_done)
        freezer.move_to(fri_lock_done)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "off"

        # 4. Saturday midnight rollover & 05:08 Berlin -> custom Fajr override unlocks again
        freezer.move_to(datetime(2026, 12, 4, 23, 0, 5, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        freezer.move_to(datetime(2026, 12, 5, 4, 8, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 5. Saturday Fajr Iqamah (07:17 Berlin) + 31 min -> non-Friday re-locks after Fajr
        freezer.move_to(datetime(2026, 12, 5, 6, 17, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)
        sat_lock_done = datetime(2026, 12, 5, 6, 48, 0, tzinfo=UTC)
        async_fire_time_changed(hass, sat_lock_done)
        freezer.move_to(sat_lock_done)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "off"


def _build_high_lat_june_month() -> list[dict[str, Any]]:
    """Build June 2026 Ramadan days with post-midnight 00:15 Ishaa and 01:20 Fajr."""
    days = build_sample_month(2026, 6, hijri_month=9, hijri_start_day=1)
    tz_id = "Europe/Berlin"
    for item in days:
        day_date = date.fromisoformat(item["date"])
        item["fajr"] = _zoned_event(day_date, 1, 20, tz_id)
        item["fajrCertain"] = _zoned_event(day_date, 1, 45, tz_id)
        item["shuruk"] = _zoned_event(day_date, 4, 43, tz_id)
        item["duha"] = _zoned_event(day_date, 5, 30, tz_id)
        item["istiwa"] = _zoned_event(day_date, 13, 10, tz_id)
        item["dhuhr"] = _zoned_event(day_date, 13, 18, tz_id)
        item["asr"] = _zoned_event(day_date, 17, 35, tz_id)
        item["asrEnd"] = _zoned_event(day_date, 20, 45, tz_id)
        item["maghrib"] = _zoned_event(day_date, 21, 36, tz_id)
        item["ishaa"] = _zoned_event(day_date, 0, 15, tz_id, day_offset=1)
        item["endIshaa"] = _zoned_event(day_date, 1, 0, tz_id, day_offset=1)
        item["halfNight"] = _zoned_event(day_date, 1, 0, tz_id, day_offset=1)
        item["thirdNight"] = _zoned_event(day_date, 0, 50, tz_id, day_offset=1)
    return days


@pytest.mark.freeze_time("2026-06-19T21:40:00Z")
async def test_high_latitude_post_midnight_ishaa_and_0120_fajr_lifecycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify post-midnight Ishaa (00:15) and early Fajr (01:20) state, Iqamah, and events."""
    await hass.config.async_set_time_zone("Europe/Berlin")

    mosque_json = build_sample_mosque_record()
    mosque_json["scheduleDesign"]["iqamah"]["ishaa"] = {
        "mode": "fixed",
        "fixedTime": "00:25",
        "minBufferMinutes": 10,
    }
    mosque_json["scheduleDesign"]["taraweehTime"] = "00:35"
    june_month = _build_high_lat_june_month()

    # Unit-verify post-midnight dailyOverride Adhan + manual Iqamah resolution
    jun_19 = DailyPrayerTimes.from_api_dict(june_month[18])
    overridden = apply_daily_override(
        jun_19,
        DailyTableOverride(
            ishaa="00:20",
            ishaa_iqamah="00:30",
        ),
    )
    assert overridden.ishaa.instant == datetime(2026, 6, 19, 22, 20, tzinfo=UTC)
    assert compute_iqamah_datetime(
        "ishaa",
        overridden,
        IqamahRule(mode="fixed", fixed_time="00:25"),
        DailyTableOverride(ishaa_iqamah="00:30"),
    ) == datetime(2026, 6, 19, 22, 30, tzinfo=UTC)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid North",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        options={"suhur_warning_minutes": 90},
        unique_id="high_lat_lifecycle_test",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json, repeat=True)
        mocked.post(RE_MONTH, payload=june_month, repeat=True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        captured: list[Event] = []

        @callback
        def _on_waqti(event: Event) -> None:
            captured.append(event)

        hass.bus.async_listen(EVENT_WAQTI, _on_waqti)

        # At 23:40 Friday Berlin: check next_occurrence points to Saturday 01:20 Fajr
        fajr_state = hass.states.get("sensor.masjid_north_fajr")
        assert fajr_state is not None
        assert fajr_state.attributes["next_occurrence"] == "2026-06-19T23:20:00+00:00"

        ishaa_iq = hass.states.get("sensor.masjid_north_ishaa_iqamah")
        assert ishaa_iq is not None
        assert ishaa_iq.state == "2026-06-19T22:25:00+00:00"

        # 1. 23:50 Friday local (21:50Z) -> suhur_warning fires before midnight for 01:20 Fajr
        freezer.move_to(datetime(2026, 6, 19, 21, 50, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert any(
            ev.data["type"] == "suhur_warning" and ev.data["prayer"] == "fajr" for ev in captured
        )

        # 2. 00:05 Saturday local (22:05Z) -> after midnight, BEFORE Friday's 00:15 Ishaa
        freezer.move_to(datetime(2026, 6, 19, 22, 5, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

        cur_win = hass.states.get("sensor.masjid_north_current_prayer_window")
        assert cur_win is not None
        assert cur_win.state == "maghrib"

        nxt = hass.states.get("sensor.masjid_north_next_prayer")
        assert nxt is not None
        assert nxt.state == "ishaa"

        nxt_time = hass.states.get("sensor.masjid_north_next_prayer_time")
        assert nxt_time is not None
        assert nxt_time.state == "2026-06-19T22:15:00+00:00"

        nxt_iq = hass.states.get("sensor.masjid_north_next_iqamah_time")
        assert nxt_iq is not None
        assert nxt_iq.state == "2026-06-19T22:25:00+00:00"

        taraweeh_state = hass.states.get("sensor.masjid_north_taraweeh")
        assert taraweeh_state is not None
        assert taraweeh_state.state == "2026-06-19T22:35:00+00:00"

        # 3. 00:15 Saturday local (22:15Z) -> Friday's post-midnight Ishaa Adhan fires
        freezer.move_to(datetime(2026, 6, 19, 22, 15, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

        assert any(
            ev.data["type"] == "adhan"
            and ev.data["prayer"] == "ishaa"
            and ev.data["prayer_date"] == "2026-06-19"
            and ev.data["prayer_weekday"] == 4
            for ev in captured
        )
        cur_win = hass.states.get("sensor.masjid_north_current_prayer_window")
        assert cur_win is not None
        assert cur_win.state == "ishaa"
        nxt = hass.states.get("sensor.masjid_north_next_prayer")
        assert nxt is not None
        assert nxt.state == "fajr"
        cong = hass.states.get("binary_sensor.masjid_north_congregation_window")
        assert cong is not None
        assert cong.state == "on"

        # 4. 00:25 & 00:35 local -> Ishaa Iqamah and Taraweeh fire post-midnight
        freezer.move_to(datetime(2026, 6, 19, 22, 25, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert any(
            ev.data["type"] == "iqamah"
            and ev.data["prayer"] == "ishaa"
            and ev.data["prayer_date"] == "2026-06-19"
            for ev in captured
        )

        freezer.move_to(datetime(2026, 6, 19, 22, 35, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert any(
            ev.data["type"] == "taraweeh" and ev.data["prayer_date"] == "2026-06-19"
            for ev in captured
        )

        # 5. 01:20 Saturday local (23:20Z) -> Fajr Adhan fires, fasting turns on
        freezer.move_to(datetime(2026, 6, 19, 23, 20, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert any(
            ev.data["type"] == "adhan"
            and ev.data["prayer"] == "fajr"
            and ev.data["prayer_date"] == "2026-06-20"
            for ev in captured
        )
        cur_win = hass.states.get("sensor.masjid_north_current_prayer_window")
        assert cur_win is not None
        assert cur_win.state == "fajr"
        fasting = hass.states.get("binary_sensor.masjid_north_fasting_active")
        assert fasting is not None
        assert fasting.state == "on"


@pytest.mark.freeze_time("2026-06-19T21:40:00Z")
async def test_high_latitude_door_blueprint_pre_midnight_fajr_and_overlap_guard(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify door blueprint pre-midnight Fajr unlock and Ishaa/Fajr overlap lock guard."""
    await hass.config.async_set_time_zone("Europe/Berlin")

    def _install_blueprint() -> None:
        src_bp = (
            Path(__file__).resolve().parent.parent
            / "blueprints"
            / "automation"
            / "waqti"
            / "mosque_door_access_control.yaml"
        )
        dest_bp = Path(
            hass.config.path(
                "blueprints",
                "automation",
                "waqti",
                "mosque_door_access_control.yaml",
            )
        )
        dest_bp.parent.mkdir(parents=True, exist_ok=True)
        dest_bp.write_text(src_bp.read_text(encoding="utf-8"), encoding="utf-8")

    await hass.async_add_executor_job(_install_blueprint)

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"mosque_strike": {"name": "Mosque Strike", "initial": False}}},
    )

    mosque_json = build_sample_mosque_record()
    mosque_json["scheduleDesign"]["iqamah"]["ishaa"] = {
        "mode": "fixed",
        "fixedTime": "00:25",
        "minBufferMinutes": 10,
    }
    june_month = _build_high_lat_june_month()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid HighLat",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="high_lat_door_blueprint_e2e",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json, repeat=True)
        mocked.post(RE_MONTH, payload=june_month, repeat=True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": [
                    {
                        "alias": "Mosque HighLat Door",
                        "use_blueprint": {
                            "path": "waqti/mosque_door_access_control.yaml",
                            "input": {
                                "prayer_event_entity": "event.masjid_highlat_prayer_event",
                                "door_relays": ["input_boolean.mosque_strike"],
                                "daily_prayer_open_event": "pre_adhan",
                                "fajr_morning_mode": "custom_before_fajr",
                                "fajr_reference_sensor": "sensor.masjid_highlat_fajr",
                                "fajr_custom_minutes_before": 90,
                                "keep_unlocked_friday_all_day": True,
                                "keep_unlocked_dhuhr_to_ishaa": True,
                                "post_iqamah_lock_delay_minutes": 30,
                                "ramadan_extra_delay_minutes": 0,
                            },
                        },
                    }
                ]
            },
        )
        await hass.async_block_till_done()

        # 1. 23:50 Friday night (21:50Z, 90m before 01:20 Fajr) -> unlocks BEFORE midnight
        freezer.move_to(datetime(2026, 6, 19, 21, 50, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 2. 00:25 Ishaa Iqamah + 31m (00:56 local, 24m before Fajr) -> stays OPEN (overlap guard)
        freezer.move_to(datetime(2026, 6, 19, 22, 25, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)
        ishaa_delay_end = datetime(2026, 6, 19, 22, 56, 0, tzinfo=UTC)
        async_fire_time_changed(hass, ishaa_delay_end)
        freezer.move_to(ishaa_delay_end)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 3. 04:18 Saturday Fajr Iqamah (04:43 - 25m Ramadan = 02:18Z) + 31m -> locks cleanly
        freezer.move_to(datetime(2026, 6, 20, 2, 18, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)
        fajr_delay_end = datetime(2026, 6, 20, 2, 49, 0, tzinfo=UTC)
        async_fire_time_changed(hass, fajr_delay_end)
        freezer.move_to(fajr_delay_end)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "off"


def _build_russia_kazan_june_month() -> list[dict[str, Any]]:
    """Build June 2026 Kazan (Europe/Moscow, DumRT) days where Fajr is 23:50 prev day."""
    tz_id = "Europe/Moscow"
    days = build_sample_month(
        2026,
        6,
        hijri_month=9,
        hijri_start_day=1,
        method="DumRT",
        timezone_id=tz_id,
    )
    for item in days:
        day_date = date.fromisoformat(item["date"])
        item["fajr"] = _zoned_event(day_date, 23, 50, tz_id, day_offset=-1)
        item["fajrCertain"] = _zoned_event(day_date, 23, 58, tz_id, day_offset=-1)
        item["shuruk"] = _zoned_event(day_date, 2, 45, tz_id)
        item["duha"] = _zoned_event(day_date, 3, 30, tz_id)
        item["istiwa"] = _zoned_event(day_date, 11, 30, tz_id)
        item["dhuhr"] = _zoned_event(day_date, 11, 35, tz_id)
        item["asr"] = _zoned_event(day_date, 16, 10, tz_id)
        item["asrEnd"] = _zoned_event(day_date, 19, 30, tz_id)
        item["maghrib"] = _zoned_event(day_date, 20, 15, tz_id)
        item["ishaa"] = _zoned_event(day_date, 22, 15, tz_id)
        item["endIshaa"] = _zoned_event(day_date, 23, 45, tz_id)
        item["halfNight"] = _zoned_event(day_date, 23, 30, tz_id)
        item["thirdNight"] = _zoned_event(day_date, 23, 35, tz_id)
    return days


def _build_russia_mosque_record() -> dict[str, Any]:
    mosque = build_sample_mosque_record(
        slug="kul-sharif-kazan",
        name="Masjid Kazan",
        base_method="DumRT",
    )
    mosque["timezone"] = "Europe/Moscow"
    mosque["latitude"] = 55.7983
    mosque["longitude"] = 49.1053
    mosque["scheduleDesign"]["iqamah"]["fajr"] = {
        "mode": "fixed",
        "fixedTime": "23:58",
        "minBufferMinutes": 8,
    }
    mosque["scheduleDesign"]["iqamah"]["ishaa"] = {
        "mode": "offset",
        "offsetMinutes": 15,
    }
    return mosque


@pytest.mark.freeze_time("2026-06-18T20:15:00Z")
async def test_russia_pre_midnight_2350_fajr_lifecycle_and_calendar(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify Russia 23:50 pre-midnight Fajr overrides, Iqamah, fasting, and calendar."""
    await hass.config.async_set_time_zone("Europe/Moscow")

    june_month = _build_russia_kazan_june_month()
    mosque_json = _build_russia_mosque_record()

    # Unit-verify pre-midnight dailyOverride Fajr + manual/fixed Fajr Iqamah (day_date - 1)
    jun_20 = DailyPrayerTimes.from_api_dict(june_month[19])
    overridden = apply_daily_override(
        jun_20,
        DailyTableOverride(fajr="23:45", fajr_iqamah="23:58"),
    )
    assert overridden.fajr.instant == datetime(2026, 6, 19, 20, 45, tzinfo=UTC)
    assert compute_iqamah_datetime(
        "fajr",
        overridden,
        IqamahRule(mode="fixed", fixed_time="23:58"),
        DailyTableOverride(fajr_iqamah="23:58"),
    ) == datetime(2026, 6, 19, 20, 58, tzinfo=UTC)
    assert compute_iqamah_datetime(
        "fajr",
        jun_20,
        IqamahRule(mode="fixed", fixed_time="23:58"),
    ) == datetime(2026, 6, 19, 20, 58, tzinfo=UTC)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid Kazan",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "kul-sharif-kazan"},
        options={"pre_adhan_minutes": 10},
        unique_id="russia_2350_fajr_lifecycle",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json, repeat=True)
        mocked.post(RE_MONTH, payload=june_month, repeat=True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        captured: list[Event] = []

        @callback
        def _on_waqti(event: Event) -> None:
            captured.append(event)

        hass.bus.async_listen(EVENT_WAQTI, _on_waqti)

        # 1. 23:40 Thursday Moscow (20:40Z) -> pre_adhan fires for Friday's 23:50 Fajr
        freezer.move_to(datetime(2026, 6, 18, 20, 40, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

        assert any(
            ev.data["type"] == "pre_adhan"
            and ev.data["prayer"] == "fajr"
            and ev.data["prayer_date"] == "2026-06-19"
            and ev.data["prayer_weekday"] == 4
            for ev in captured
        )
        cong = hass.states.get("binary_sensor.masjid_kazan_congregation_window")
        assert cong is not None
        assert cong.state == "on"

        # 2. 23:50 Thursday Moscow (20:50Z) -> Fajr Adhan, window=fajr, fasting=on, next=shuruk
        freezer.move_to(datetime(2026, 6, 18, 20, 50, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

        assert any(
            ev.data["type"] == "adhan"
            and ev.data["prayer"] == "fajr"
            and ev.data["prayer_date"] == "2026-06-19"
            and ev.data["prayer_weekday"] == 4
            for ev in captured
        )
        cur_win = hass.states.get("sensor.masjid_kazan_current_prayer_window")
        assert cur_win is not None
        assert cur_win.state == "fajr"

        fasting = hass.states.get("binary_sensor.masjid_kazan_fasting_active")
        assert fasting is not None
        assert fasting.state == "on"

        nxt = hass.states.get("sensor.masjid_kazan_next_prayer")
        assert nxt is not None
        assert nxt.state == "shuruk"
        nxt_time = hass.states.get("sensor.masjid_kazan_next_prayer_time")
        assert nxt_time is not None
        assert nxt_time.state == "2026-06-18T23:45:00+00:00"

        fajr_state = hass.states.get("sensor.masjid_kazan_fajr")
        assert fajr_state is not None
        assert fajr_state.attributes["next_occurrence"] == "2026-06-19T20:50:00+00:00"

        # 3. 23:58 & 23:59 Thursday Moscow -> Fajr Iqamah fires & next_iqamah stays valid
        freezer.move_to(datetime(2026, 6, 18, 20, 58, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert any(
            ev.data["type"] == "iqamah"
            and ev.data["prayer"] == "fajr"
            and ev.data["prayer_date"] == "2026-06-19"
            and ev.data["prayer_weekday"] == 4
            for ev in captured
        )

        freezer.move_to(datetime(2026, 6, 18, 20, 59, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        nxt_iq = hass.states.get("sensor.masjid_kazan_next_iqamah_time")
        assert nxt_iq is not None
        assert nxt_iq.state != "unknown"

        # 4. Calendar query for Thursday 2026-06-18 includes 23:50 pre-midnight Fajr event
        cal_resp = cast(
            dict[str, Any],
            await hass.services.async_call(
                "calendar",
                "get_events",
                {
                    "entity_id": "calendar.masjid_kazan_prayer_schedule",
                    "start_date_time": "2026-06-18T00:00:00+03:00",
                    "end_date_time": "2026-06-18T23:59:59+03:00",
                },
                blocking=True,
                return_response=True,
            ),
        )
        events = cal_resp["calendar.masjid_kazan_prayer_schedule"]["events"]
        assert any(
            ev["summary"] == "Fajr Prayer" and ev["start"].startswith("2026-06-18T23:50:00")
            for ev in events
        )


@pytest.mark.freeze_time("2026-06-18T20:15:00Z")
async def test_russia_2350_fajr_door_blueprint_thursday_night_stays_open_all_friday(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify door blueprint treats Thursday 23:50 Fajr as Friday's morning & keeps Friday open."""
    await hass.config.async_set_time_zone("Europe/Moscow")

    def _install_blueprint() -> None:
        src_bp = (
            Path(__file__).resolve().parent.parent
            / "blueprints"
            / "automation"
            / "waqti"
            / "mosque_door_access_control.yaml"
        )
        dest_bp = Path(
            hass.config.path(
                "blueprints",
                "automation",
                "waqti",
                "mosque_door_access_control.yaml",
            )
        )
        dest_bp.parent.mkdir(parents=True, exist_ok=True)
        dest_bp.write_text(src_bp.read_text(encoding="utf-8"), encoding="utf-8")

    await hass.async_add_executor_job(_install_blueprint)

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"mosque_strike": {"name": "Mosque Strike", "initial": False}}},
    )

    june_month = _build_russia_kazan_june_month()
    mosque_json = _build_russia_mosque_record()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid Kazan Door",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "kul-sharif-kazan"},
        unique_id="russia_door_blueprint_e2e",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json, repeat=True)
        mocked.post(RE_MONTH, payload=june_month, repeat=True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": [
                    {
                        "alias": "Mosque Kazan Door",
                        "use_blueprint": {
                            "path": "waqti/mosque_door_access_control.yaml",
                            "input": {
                                "prayer_event_entity": "event.masjid_kazan_door_prayer_event",
                                "door_relays": ["input_boolean.mosque_strike"],
                                "daily_prayer_open_event": "pre_adhan",
                                "fajr_morning_mode": "custom_before_fajr",
                                "fajr_reference_sensor": "sensor.masjid_kazan_door_fajr",
                                "fajr_custom_minutes_before": 25,
                                "keep_unlocked_friday_all_day": True,
                                "keep_unlocked_dhuhr_to_ishaa": True,
                                "post_iqamah_lock_delay_minutes": 30,
                                "ramadan_extra_delay_minutes": 0,
                            },
                        },
                    }
                ]
            },
        )
        await hass.async_block_till_done()

        # 1. 23:25 Thursday Moscow (20:25Z, 25m before 23:50 Fajr) -> unlocks
        freezer.move_to(datetime(2026, 6, 18, 20, 25, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 2. 23:58 Thursday Moscow (Friday's Fajr Iqamah, prayer_weekday=4) + 31m -> stays OPEN
        freezer.move_to(datetime(2026, 6, 18, 20, 58, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        freezer.move_to(datetime(2026, 6, 18, 21, 29, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "on"

        # 3. 22:30 Friday Ishaa Iqamah (19:30Z) + 31m (23:01 Friday) -> locks cleanly
        freezer.move_to(datetime(2026, 6, 19, 19, 30, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)
        ishaa_lock_done = datetime(2026, 6, 19, 20, 1, 0, tzinfo=UTC)
        async_fire_time_changed(hass, ishaa_lock_done)
        freezer.move_to(ishaa_lock_done)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        strike = hass.states.get("input_boolean.mosque_strike")
        assert strike is not None
        assert strike.state == "off"


async def _install_waqti_blueprint(hass: HomeAssistant, filename: str) -> None:
    """Copy a Waqti blueprint YAML into the test Home Assistant config directory."""

    def _copy() -> None:
        src_bp = (
            Path(__file__).resolve().parent.parent
            / "blueprints"
            / "automation"
            / "waqti"
            / filename
        )
        dest_bp = Path(hass.config.path("blueprints", "automation", "waqti", filename))
        dest_bp.parent.mkdir(parents=True, exist_ok=True)
        dest_bp.write_text(src_bp.read_text(encoding="utf-8"), encoding="utf-8")

    await hass.async_add_executor_job(_copy)


@pytest.mark.freeze_time("2026-12-04T03:30:00Z")
async def test_hvac_lighting_prep_blueprint_custom_before_fajr(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify HVAC & lighting prep starts at custom pre-Fajr minutes and returns to eco."""
    await _install_waqti_blueprint(hass, "mosque_home_hvac_lighting_prep.yaml")

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"prep_light": {"name": "Prep Light", "initial": False}}},
    )
    climate_calls = async_mock_service(hass, "climate", "set_temperature")

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid HVAC Test",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="hvac_custom_fajr_e2e",
    )
    entry.add_to_hass(hass)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=build_sample_mosque_record(), repeat=True)
        mocked.post(RE_MONTH, payload=build_sample_month(2026, 12))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": [
                    {
                        "alias": "Mosque Pre-Prayer Heating & Lights",
                        "use_blueprint": {
                            "path": "waqti/mosque_home_hvac_lighting_prep.yaml",
                            "input": {
                                "prayer_event_entity": "event.masjid_hvac_test_prayer_event",
                                "climate_entities": ["climate.prayer_hall"],
                                "comfort_temperature": 21.5,
                                "eco_temperature": 17.5,
                                "prep_lights": ["input_boolean.prep_light"],
                                "prep_at_fajr": True,
                                "prep_at_daily_prayers": False,
                                "prep_at_jumuah": False,
                                "prep_start_mode": "custom_before_fajr",
                                "fajr_reference_sensor": "sensor.masjid_hvac_test_fajr",
                                "fajr_custom_minutes_before": 45,
                                "setback_delay_minutes": 60,
                            },
                        },
                    }
                ]
            },
        )
        await hass.async_block_till_done()

        light_state = hass.states.get("input_boolean.prep_light")
        assert light_state is not None
        assert light_state.state == "off"
        assert climate_calls == []

        # 1. 04:58 Berlin (03:58Z = 45 min before 05:43 Fajr) -> comfort temp & lights ON
        freezer.move_to(datetime(2026, 12, 4, 3, 58, 0, tzinfo=UTC))
        async_fire_time_changed(hass)
        for _ in range(10):
            await asyncio.sleep(0)

        light_state = hass.states.get("input_boolean.prep_light")
        assert light_state is not None
        assert light_state.state == "on"
        assert len(climate_calls) == 1
        assert climate_calls[0].data["temperature"] == 21.5

        # 2. 61 min later (05:59 Berlin / 04:59Z) -> eco temperature & lights OFF
        eco_done = datetime(2026, 12, 4, 4, 59, 0, tzinfo=UTC)
        async_fire_time_changed(hass, eco_done)
        freezer.move_to(eco_done)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

        light_state = hass.states.get("input_boolean.prep_light")
        assert light_state is not None
        assert light_state.state == "off"
        assert len(climate_calls) == 2
        assert climate_calls[1].data["temperature"] == 17.5
