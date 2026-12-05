"""End-to-end tests for Calendar, Image, Mosque Studio features, Ramadan/Eid, and countdowns."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest
from aioresponses import aioresponses
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.image import async_get_image
from homeassistant.core import Event, HomeAssistant, callback
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.waqti.const import (
    CONF_ELEVATION,
    CONF_METHOD,
    CONF_MODE,
    CONF_MOSQUE_SLUG,
    CONF_TIMEZONE,
    DOMAIN,
    EVENT_WAQTI,
    MODE_MANUAL,
    MODE_MOSQUE_SYNC,
)

from .conftest import build_sample_month, build_sample_mosque_record

RE_MONTH = re.compile(r"^https://api\.waqti\.app/v1/prayer/times/month(\?.*)?$")
RE_MOSQUE = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques/[^/?]+$")


@pytest.mark.freeze_time("2026-12-04T04:30:00Z")
async def test_calendar_image_multi_jumuah_announcements_countdown_and_eid(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify Calendar, Mosque Logo Image, Imsak, Countdown Chime, and Announcements."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid As-Salam Berlin",
        data={
            CONF_MODE: MODE_MOSQUE_SYNC,
            CONF_MOSQUE_SLUG: "al-salam-berlin",
        },
        unique_id="mosque_full_parity_test",
    )
    entry.add_to_hass(hass)

    # Dec 4, 2026 is Friday during Ramadan (Hijri month 9 day 14)
    mosque_json = build_sample_mosque_record()
    dec_month = build_sample_month(2026, 12, hijri_month=9, hijri_start_day=11, combine_ishaa=True)
    mar_month = build_sample_month(2027, 3, hijri_month=10, hijri_start_day=1)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # 1. Imsak, Duration, 2nd Jumu'ah, Taraweeh, Qiyam, Eid, Khutbah, Directory Info & Announcements
    imsak = hass.states.get("sensor.masjid_as_salam_berlin_imsak")
    assert imsak is not None
    # Fajr 04:43Z - 10m = 04:33Z
    assert imsak.state.startswith("2026-12-04T04:33:00")
    assert imsak.attributes["offset_minutes"] == 10

    fasting_dur = hass.states.get("sensor.masjid_as_salam_berlin_fasting_duration")
    assert fasting_dur is not None
    assert float(fasting_dur.state) == pytest.approx(10.28, rel=0.01)

    jumuah2_k = hass.states.get("sensor.masjid_as_salam_berlin_2nd_jumu_ah_khutbah")
    jumuah2_iq = hass.states.get("sensor.masjid_as_salam_berlin_2nd_jumu_ah_iqamah")
    assert jumuah2_k is not None
    assert jumuah2_iq is not None
    assert jumuah2_k.state.startswith("2026-12-04T12:45:00")
    assert jumuah2_k.attributes["shift_number"] == 2
    assert jumuah2_k.attributes["total_shifts"] == 2
    assert jumuah2_k.attributes["languages"] == ["Turkish", "German"]

    taraweeh = hass.states.get("sensor.masjid_as_salam_berlin_taraweeh")
    qiyam = hass.states.get("sensor.masjid_as_salam_berlin_qiyam_al_layl")
    eid_sensor = hass.states.get("sensor.masjid_as_salam_berlin_next_eid_prayer")
    assert taraweeh is not None
    assert taraweeh.state.startswith("2026-12-04T20:30:00")
    assert qiyam is not None
    assert qiyam.state.startswith("2026-12-04T02:30:00")
    assert eid_sensor is not None
    assert eid_sensor.state.startswith("2027-03-10T07:00:00")
    assert eid_sensor.attributes["eid_type"] == "fitr"

    khutbah = hass.states.get("sensor.masjid_as_salam_berlin_friday_khutbah_topic")
    assert khutbah is not None
    assert khutbah.state == "Patience and Gratitude in Winter"
    assert khutbah.attributes["khatib_name"] == "Imam Ahmad"

    ann = hass.states.get("sensor.masjid_as_salam_berlin_active_mosque_announcement")
    assert ann is not None
    assert ann.state == "Janaza Prayer Notice"
    assert ann.attributes["active_count"] == 1
    assert ann.attributes["urgent"] is True

    mosque_info = hass.states.get("sensor.masjid_as_salam_berlin_mosque_directory_info")
    assert mosque_info is not None
    assert mosque_info.state == "DITIB"
    assert mosque_info.attributes["women_area"] == "yes"
    assert mosque_info.attributes["zakat_al_fitr_note"] == "12 EUR per person"

    combine_bs = hass.states.get(
        "binary_sensor.masjid_as_salam_berlin_combine_maghrib_ishaa_recommended"
    )
    urgent_bs = hass.states.get("binary_sensor.masjid_as_salam_berlin_urgent_mosque_announcement")
    assert combine_bs is not None
    assert combine_bs.state == "on"
    assert urgent_bs is not None
    assert urgent_bs.state == "on"
    assert urgent_bs.attributes["category"] == "janaza"

    # 2. ImageEntity serves verified PNG bytes
    logo_state = hass.states.get("image.masjid_as_salam_berlin_mosque_logo")
    assert logo_state is not None
    image_obj = await async_get_image(hass, "image.masjid_as_salam_berlin_mosque_logo")
    assert image_obj.content_type == "image/png"
    assert image_obj.content.startswith(b"\x89PNG")

    # 3. CalendarEntity returns upcoming prayer events & lazily fetches March 2027 (Eid!)
    cal_state = hass.states.get("calendar.masjid_as_salam_berlin_prayer_schedule")
    assert cal_state is not None
    assert cal_state.state == "off"  # 04:30Z is before 04:43Z Fajr

    cal_result = cast(
        dict[str, Any],
        await hass.services.async_call(
            "calendar",
            "get_events",
            {
                "entity_id": "calendar.masjid_as_salam_berlin_prayer_schedule",
                "start_date_time": "2026-12-04T00:00:00+01:00",
                "end_date_time": "2026-12-04T23:59:59+01:00",
            },
            blocking=True,
            return_response=True,
        ),
    )
    dec4_events: list[dict[str, Any]] = cal_result[
        "calendar.masjid_as_salam_berlin_prayer_schedule"
    ]["events"]
    summaries = [ev["summary"] for ev in dec4_events]
    assert "Fajr Prayer" in summaries
    assert "1st Jumu'ah" in summaries
    assert "2nd Jumu'ah" in summaries
    assert "Taraweeh Prayer" in summaries
    assert "Qiyam al-Layl" in summaries

    # Query March 10, 2027 -> fetches uncached month on demand & surfaces Eid al-Fitr event
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=mar_month)
        eid_result = cast(
            dict[str, Any],
            await hass.services.async_call(
                "calendar",
                "get_events",
                {
                    "entity_id": "calendar.masjid_as_salam_berlin_prayer_schedule",
                    "start_date_time": "2027-03-10T00:00:00+01:00",
                    "end_date_time": "2027-03-10T12:00:00+01:00",
                },
                blocking=True,
                return_response=True,
            ),
        )
    mar10_events: list[dict[str, Any]] = eid_result[
        "calendar.masjid_as_salam_berlin_prayer_schedule"
    ]["events"]
    assert any(ev["summary"] == "Eid al-Fitr" for ev in mar10_events)

    # 4. Listen for imsak, pre_iqamah_countdown, shift-2 Jumu'ah, and live announcement events
    bus_events: list[Event] = []

    @callback
    def _on_waqti(event: Event) -> None:
        bus_events.append(event)

    hass.bus.async_listen(EVENT_WAQTI, _on_waqti)

    # Imsak at 04:33Z
    freezer.move_to(datetime(2026, 12, 4, 4, 33, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert any(ev.data["type"] == "imsak" for ev in bus_events)

    # Fajr Iqamah (Shuruk 06:52Z - 25m in Ramadan = 06:27Z); countdown = 120s before = 06:25Z
    freezer.move_to(datetime(2026, 12, 4, 6, 25, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert any(
        ev.data["type"] == "pre_iqamah_countdown" and ev.data["prayer"] == "fajr"
        for ev in bus_events
    )

    # 2nd Jumu'ah Khutbah at 13:45 Berlin = 12:45Z
    freezer.move_to(datetime(2026, 12, 4, 12, 45, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert any(
        ev.data["type"] == "jumuah_khutbah"
        and ev.data.get("shift") == 2
        and ev.data.get("total_shifts") == 2
        for ev in bus_events
    )

    # New urgent announcement published during coordinator refresh fires mosque_announcement event!
    mosque_v2 = build_sample_mosque_record(updated_at_epoch_seconds=1796499999)
    mosque_v2["scheduleDesign"]["announcements"].append(
        {
            "id": "ann-new-2",
            "title": "Iftar Tonight Sponsored",
            "body": "Community Iftar begins immediately after Maghrib.",
            "pinned": False,
            "urgent": True,
            "category": "ramadan",
            "startsAtIso": "2026-12-01",
            "expiresAtIso": "2026-12-20",
        }
    )
    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_v2)
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

    assert any(
        ev.data["type"] == "mosque_announcement" and ev.data.get("announcement_id") == "ann-new-2"
        for ev in bus_events
    )


@pytest.mark.freeze_time("2026-12-04T09:00:00Z")
async def test_manual_mode_has_no_logo_entity_and_resolves_eid_by_hijri_date(
    hass: HomeAssistant,
) -> None:
    """Verify Manual Home mode omits Mosque Sync entities and resolves Hijri Eid dates."""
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
        options={
            "special_prayers": {
                "taraweeh_time": "21:15",
                "eid_fitr_salah_time": "08:30",
            }
        },
        unique_id="manual_no_logo_test",
    )
    entry.add_to_hass(hass)

    # Set Hijri month 10 day 1 on Dec 10, 2026 in fixture to test automatic 1 Shawwal Eid matching
    dec_month = build_sample_month(2026, 12, hijri_month=9, hijri_start_day=25)
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert hass.states.get("image.home_berlin_mosque_logo") is None
    assert hass.states.get("sensor.home_berlin_active_mosque_announcement") is None
    assert hass.states.get("binary_sensor.home_berlin_urgent_mosque_announcement") is None

    eid_sensor = hass.states.get("sensor.home_berlin_next_eid_prayer")
    assert eid_sensor is not None
    # Hijri 9/25 on Dec 1 -> 9/30 on Dec 6 -> 10/1 (Eid al-Fitr!) on Dec 7 at 08:30 Berlin = 07:30Z
    expected_local = datetime(2026, 12, 7, 8, 30, tzinfo=ZoneInfo("Europe/Berlin"))
    assert eid_sensor.state.startswith(expected_local.astimezone(UTC).strftime("%Y-%m-%dT%H:%M"))
