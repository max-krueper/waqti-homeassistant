"""End-to-end entity, schedule transition, event firing, device trigger, and diagnostics tests."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import pytest
from aioresponses import aioresponses
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.device_automation.exceptions import (
    InvalidDeviceAutomationConfig,
)
from homeassistant.const import CONF_DEVICE_ID, CONF_DOMAIN, CONF_PLATFORM, CONF_TYPE
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.trigger import TriggerInfo
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.waqti.const import (
    ATTRIBUTION,
    CONF_MODE,
    CONF_MOSQUE_SLUG,
    CONF_PRE_ADHAN_MINUTES,
    CONF_PRE_IQAMAH_MINUTES,
    CONF_SILENCE_MINUTES,
    CONF_SUHUR_WARNING_MINUTES,
    DOMAIN,
    EVENT_WAQTI,
    MODE_MOSQUE_SYNC,
)
from custom_components.waqti.device_trigger import (
    CONF_SUBTYPE,
    async_attach_trigger,
    async_get_triggers,
    async_validate_trigger_config,
)
from custom_components.waqti.diagnostics import async_get_config_entry_diagnostics

from .conftest import build_sample_month, build_sample_mosque_record

RE_MONTH = re.compile(r"^https://api\.waqti\.app/v1/prayer/times/month(\?.*)?$")
RE_MOSQUE = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques/[^/?]+$")


@pytest.mark.freeze_time("2026-12-04T10:30:00Z")
async def test_mosque_sync_entities_karahah_hijri_events_and_diagnostics(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Verify full Mosque Sync lifecycle: sensors, binary sensors, events, triggers, diagnostics."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Masjid As-Salam Berlin",
        data={
            CONF_MODE: MODE_MOSQUE_SYNC,
            CONF_MOSQUE_SLUG: "al-salam-berlin",
        },
        options={
            CONF_PRE_ADHAN_MINUTES: 10,
            CONF_PRE_IQAMAH_MINUTES: 5,
            CONF_SUHUR_WARNING_MINUTES: 30,
            CONF_SILENCE_MINUTES: 15,
        },
        unique_id="mosque_e2e_test",
    )
    entry.add_to_hass(hass)

    # Dec 4, 2026 is Friday; set Hijri month 9 day 14 so Ramadan & Maghrib rollover are exercised
    mosque_json = build_sample_mosque_record()
    dec_month = build_sample_month(2026, 12, hijri_month=9, hijri_start_day=11)

    with aioresponses() as mocked:
        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_MONTH, payload=dec_month)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # At 10:30Z (11:30 Berlin): between Duha (07:45Z) and Istiwa (10:49Z)
    current_prayer = hass.states.get("sensor.masjid_as_salam_berlin_current_prayer_window")
    assert current_prayer is not None
    assert current_prayer.state == "duha"
    assert current_prayer.attributes["attribution"] == ATTRIBUTION

    next_prayer = hass.states.get("sensor.masjid_as_salam_berlin_next_prayer")
    assert next_prayer is not None
    # On Friday before Jumu'ah Khutbah (12:00Z / 13:00 Berlin), Dhuhr (11:06Z) is next
    assert next_prayer.state == "dhuhr"

    qibla = hass.states.get("sensor.masjid_as_salam_berlin_qibla_bearing")
    assert qibla is not None
    assert 135.0 < float(qibla.state) < 138.0

    hijri = hass.states.get("sensor.masjid_as_salam_berlin_hijri_date")
    assert hijri is not None
    assert hijri.state == "14 Ramadan 1448 AH"
    assert hijri.attributes["is_ramadan"] is True

    prohibited = hass.states.get(
        "binary_sensor.masjid_as_salam_berlin_prohibited_prayer_time_karahah"
    )
    assert prohibited is not None
    assert prohibited.state == "off"

    fasting = hass.states.get("binary_sensor.masjid_as_salam_berlin_fasting_active")
    assert fasting is not None
    assert fasting.state == "on"

    # Subscribe to waqti_event bus and device trigger
    captured_bus_events: list[Event] = []

    @callback
    def _on_bus(event: Event) -> None:
        captured_bus_events.append(event)

    hass.bus.async_listen(EVENT_WAQTI, _on_bus)

    device_reg = dr.async_get(hass)
    device = device_reg.async_get_device(identifiers={(DOMAIN, entry.entry_id)})
    assert device is not None
    assert device.manufacturer == "Waqti"
    assert device.configuration_url == "https://www.waqti.app/mosques/al-salam-berlin"

    triggers = await async_get_triggers(hass, device.id)
    assert any(t[CONF_TYPE] == "adhan" and t[CONF_SUBTYPE] == "dhuhr" for t in triggers)
    validated = await async_validate_trigger_config(
        hass,
        {
            CONF_PLATFORM: "device",
            CONF_DEVICE_ID: device.id,
            CONF_DOMAIN: DOMAIN,
            CONF_TYPE: "adhan",
            CONF_SUBTYPE: "dhuhr",
        },
    )
    trigger_hits: list[dict[str, Any]] = []

    async def _trigger_action(
        run_variables: dict[str, Any], context: Context | None = None
    ) -> None:
        trigger_hits.append(run_variables)

    unsub_trigger = await async_attach_trigger(
        hass,
        validated,
        _trigger_action,
        TriggerInfo(
            domain="automation",
            name="Test Dhuhr Adhan",
            home_assistant_start=False,
            variables={},
            trigger_data={"id": "0", "idx": "0", "alias": None},
        ),
    )

    with pytest.raises(InvalidDeviceAutomationConfig):
        await async_get_triggers(hass, "nonexistent-device-id")

    # 1. Advance into Istiwa prohibited window (10:50Z, between 10:49Z and 11:06Z)
    freezer.move_to(datetime(2026, 12, 4, 10, 50, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    prohibited = hass.states.get(
        "binary_sensor.masjid_as_salam_berlin_prohibited_prayer_time_karahah"
    )
    assert prohibited is not None
    assert prohibited.state == "on"
    assert prohibited.attributes["reason"] == "istiwa"

    congregation = hass.states.get("binary_sensor.masjid_as_salam_berlin_congregation_window")
    assert congregation is not None
    assert congregation.state == "off"

    # 2. Advance to 10:56Z -> pre_adhan for Dhuhr (11:06Z - 10m = 10:56Z)
    freezer.move_to(datetime(2026, 12, 4, 10, 56, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    congregation = hass.states.get("binary_sensor.masjid_as_salam_berlin_congregation_window")
    assert congregation is not None
    assert congregation.state == "on"
    assert any(
        ev.data["type"] == "pre_adhan" and ev.data["prayer"] == "dhuhr"
        for ev in captured_bus_events
    )

    # 3. Advance to 11:06Z -> Dhuhr Adhan fires EventEntity, bus event, and device trigger
    freezer.move_to(datetime(2026, 12, 4, 11, 6, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    prayer_event = hass.states.get("event.masjid_as_salam_berlin_prayer_event")
    assert prayer_event is not None
    assert prayer_event.attributes["event_type"] == "adhan"
    assert prayer_event.attributes["prayer"] == "dhuhr"
    assert len(trigger_hits) == 1

    # 4. Advance to 12:00Z -> Friday Jumu'ah Khutbah event fires (13:00 Berlin = 12:00Z)
    freezer.move_to(datetime(2026, 12, 4, 12, 0, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert any(ev.data["type"] == "jumuah_khutbah" for ev in captured_bus_events)

    # 5. Advance to 14:10Z -> Sunset Karahah window (between asrEnd 14:06Z and maghrib 15:02Z)
    freezer.move_to(datetime(2026, 12, 4, 14, 10, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    prohibited = hass.states.get(
        "binary_sensor.masjid_as_salam_berlin_prohibited_prayer_time_karahah"
    )
    assert prohibited is not None
    assert prohibited.state == "on"
    assert prohibited.attributes["reason"] == "sunset"

    # 6. Advance to 15:02Z -> Maghrib / Iftar: Hijri advances to 15 Ramadan, fasting turns off!
    freezer.move_to(datetime(2026, 12, 4, 15, 2, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    hijri = hass.states.get("sensor.masjid_as_salam_berlin_hijri_date")
    assert hijri is not None
    assert hijri.state == "15 Ramadan 1448 AH"

    fasting = hass.states.get("binary_sensor.masjid_as_salam_berlin_fasting_active")
    assert fasting is not None
    assert fasting.state == "off"
    assert any(ev.data["type"] == "iftar" for ev in captured_bus_events)

    # 7. Diagnostics redacts coordinates cleanly
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["mosque_profile"]["latitude"] == "**REDACTED**"
    assert diag["mosque_profile"]["longitude"] == "**REDACTED**"
    assert diag["mosque_profile"]["slug"] == "al-salam-berlin"
    assert diag["today_validity"]["fajr"] == "Valid"

    unsub_trigger()


@pytest.mark.freeze_time("2026-12-05T07:10:00Z")
async def test_manual_mosque_local_iqamah_sunrise_karahah_and_midnight_rollover(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test Manual Mosque setup with local Iqamah/Jumuah, sunrise Karahah, and options reload."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Local Mosque",
        data={
            "mode": "manual",
            "name": "Local Mosque",
            "latitude": 52.52,
            "longitude": 13.405,
            "elevation": 34.0,
            "timezone": "Europe/Berlin",
            "method": "Ihtiyat",
            "asr_method": "OneShadowLength",
            "fajr_mode": "Ihtiyat",
            "profile_type": "mosque",
        },
        options={
            "iqamah_rules": {
                "fajr": {"mode": "offset", "offsetMinutes": 20},
                "dhuhr": {"mode": "fixed", "fixedTime": "12:30"},
                "asr": {"mode": "offset", "offsetMinutes": 15},
                "maghrib": {"mode": "offset", "offsetMinutes": 5},
                "ishaa": {"mode": "offset", "offsetMinutes": 15},
            },
            "jumuah": {
                "jumuah_enabled": True,
                "jumuah_khutbah_time": "13:15",
                "jumuah_iqamah_time": "13:45",
            },
        },
        unique_id="manual_mosque_e2e",
    )
    entry.add_to_hass(hass)

    dec_month = build_sample_month(2026, 12, hijri_month=6, hijri_start_day=21)
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=dec_month, repeat=True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # At 07:10Z (08:10 Berlin): between Shuruk (06:52Z) and Duha (07:45Z) -> sunrise Karahah
    prohibited = hass.states.get("binary_sensor.local_mosque_prohibited_prayer_time_karahah")
    assert prohibited is not None
    assert prohibited.state == "on"
    assert prohibited.attributes["reason"] == "sunrise"

    fajr_iq = hass.states.get("sensor.local_mosque_fajr_iqamah")
    assert fajr_iq is not None
    assert fajr_iq.state.startswith("2026-12-05T05:03:00")

    jumuah_iq = hass.states.get("sensor.local_mosque_jumu_ah_iqamah")
    assert jumuah_iq is not None
    # Next Friday from Saturday Dec 5 is Dec 11 (13:45 Berlin = 12:45Z)
    assert jumuah_iq.state.startswith("2026-12-11T12:45:00")

    # Advance across midnight Berlin (23:00:05Z Dec 5 = 00:00:05 Dec 6) -> Fajr updates to Dec 6
    freezer.move_to(datetime(2026, 12, 5, 23, 0, 5, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    fajr_sensor = hass.states.get("sensor.local_mosque_fajr")
    assert fajr_sensor is not None
    assert fajr_sensor.state.startswith("2026-12-06T04:43:00")

    # Trigger options update -> exercises _async_update_listener reload cleanly
    with aioresponses() as mocked:
        mocked.post(RE_MONTH, payload=dec_month, repeat=True)
        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, CONF_PRE_ADHAN_MINUTES: 12},
        )
        await hass.async_block_till_done()
    assert entry.runtime_data.schedule_engine.resolve_lead_minutes()[0] == 12
