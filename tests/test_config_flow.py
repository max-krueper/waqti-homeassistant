"""Tests for Waqti config flow, reconfigure flow, and options flow."""

from __future__ import annotations

import re
from datetime import date
from unittest.mock import AsyncMock, patch

from aioresponses import aioresponses
from homeassistant import config_entries
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.waqti.const import (
    CONF_ASR_METHOD,
    CONF_EID_FITR_DATE,
    CONF_EID_FITR_SALAH_TIME,
    CONF_ELEVATION,
    CONF_FAJR_MODE,
    CONF_IMSAK_OFFSET_MINUTES,
    CONF_IQAMAH_RULES,
    CONF_JUMUAH,
    CONF_JUMUAH_2_ENABLED,
    CONF_JUMUAH_2_IQAMAH_TIME,
    CONF_JUMUAH_2_KHUTBAH_TIME,
    CONF_JUMUAH_ENABLED,
    CONF_JUMUAH_IQAMAH_TIME,
    CONF_JUMUAH_KHUTBAH_TIME,
    CONF_METHOD,
    CONF_MODE,
    CONF_MOSQUE_IDENTIFIER,
    CONF_MOSQUE_SLUG,
    CONF_OVERRIDES,
    CONF_PRE_ADHAN_MINUTES,
    CONF_PRE_IQAMAH_COUNTDOWN_SECONDS,
    CONF_PRE_IQAMAH_MINUTES,
    CONF_PROFILE_TYPE,
    CONF_QIYAM_TIME,
    CONF_RADIUS_KM,
    CONF_SEARCH_QUERY,
    CONF_SILENCE_MINUTES,
    CONF_SPECIAL_PRAYERS,
    CONF_SUHUR_WARNING_MINUTES,
    CONF_TARAWEEH_TIME,
    CONF_TIMEZONE,
    DOMAIN,
    MODE_MANUAL,
    MODE_MOSQUE_SYNC,
    PROFILE_MOSQUE,
)

from .conftest import (
    build_sample_day,
    build_sample_mosque_record,
    build_sample_mosque_search_hit,
)

RE_DAY = re.compile(r"^https://api\.waqti\.app/v1/prayer/times(\?.*)?$")
RE_SEARCH = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques\?.*")
RE_MOSQUE = re.compile(r"^https://mosques\.waqti\.app/api/v1/mosques/[^/?]+$")


async def test_mosque_sync_direct_slug_and_duplicate_abort(hass: HomeAssistant) -> None:
    """Test creating a Mosque Sync entry via direct URL/slug and aborting duplicates."""
    day_json = build_sample_day(date(2026, 12, 4))
    mosque_json = build_sample_mosque_record()

    with (
        patch(
            "custom_components.waqti.async_setup_entry",
            new=AsyncMock(return_value=True),
        ) as mock_setup,
        aioresponses() as mocked,
    ):
        mocked.get(RE_MOSQUE, payload=mosque_json, repeat=True)
        mocked.post(RE_DAY, payload=day_json, repeat=True)

        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.MENU

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": MODE_MOSQUE_SYNC}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == MODE_MOSQUE_SYNC

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_MOSQUE_IDENTIFIER: "https://www.waqti.app/mosques/al-salam-berlin",
                CONF_SEARCH_QUERY: "",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_RADIUS_KM: 25.0,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Masjid As-Salam Berlin"
        assert result["data"] == {
            CONF_MODE: MODE_MOSQUE_SYNC,
            CONF_MOSQUE_SLUG: "al-salam-berlin",
            "mosque_id": "11111111-2222-3333-4444-555555555555",
            "mosque_name": "Masjid As-Salam Berlin",
        }
        assert len(mock_setup.mock_calls) == 1

        # Second attempt with same mosque aborts as already_configured
        dup_res = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        dup_res = await hass.config_entries.flow.async_configure(
            dup_res["flow_id"], {"next_step_id": MODE_MOSQUE_SYNC}
        )
        dup_res = await hass.config_entries.flow.async_configure(
            dup_res["flow_id"],
            {
                CONF_MOSQUE_IDENTIFIER: "al-salam-berlin",
                CONF_SEARCH_QUERY: "",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_RADIUS_KM: 25.0,
            },
        )
        assert dup_res["type"] is FlowResultType.ABORT
        assert dup_res["reason"] == "already_configured"


async def test_mosque_sync_search_and_error_recovery(hass: HomeAssistant) -> None:
    """Test searching nearby mosques, handling empty/error states, then selecting a hit."""
    day_json = build_sample_day(date(2026, 12, 4))
    mosque_json = build_sample_mosque_record(slug="omar-mosque-berlin", name="Omar Mosque")
    hit_json = build_sample_mosque_search_hit(slug="omar-mosque-berlin", name="Omar Mosque")

    with (
        patch(
            "custom_components.waqti.async_setup_entry",
            new=AsyncMock(return_value=True),
        ),
        aioresponses() as mocked,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": MODE_MOSQUE_SYNC}
        )

        # 1. Empty search results -> no_mosques_found
        mocked.get(RE_SEARCH, payload=[])
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_MOSQUE_IDENTIFIER: "",
                CONF_SEARCH_QUERY: "Unknown",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_RADIUS_KM: 10.0,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "no_mosques_found"}

        # 2. Direct lookup 404 -> mosque_not_found
        mocked.get(RE_MOSQUE, status=404)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_MOSQUE_IDENTIFIER: "missing-mosque",
                CONF_SEARCH_QUERY: "",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_RADIUS_KM: 10.0,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "mosque_not_found"}

        # 3. Successful search -> mosque_select -> create entry
        mocked.get(RE_SEARCH, payload=[hit_json])
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_MOSQUE_IDENTIFIER: "",
                CONF_SEARCH_QUERY: "Omar",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_RADIUS_KM: 10.0,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "mosque_select"

        mocked.get(RE_MOSQUE, payload=mosque_json)
        mocked.post(RE_DAY, payload=day_json)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MOSQUE_SLUG: "omar-mosque-berlin"}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Omar Mosque"
        assert result["data"][CONF_MOSQUE_SLUG] == "omar-mosque-berlin"


async def test_manual_flow_validation_errors_and_reconfigure(
    hass: HomeAssistant,
) -> None:
    """Test manual setup, timezone/connection error recovery, and reconfigure flow."""
    day_json = build_sample_day(date(2026, 12, 4))

    with (
        patch(
            "custom_components.waqti.async_setup_entry",
            new=AsyncMock(return_value=True),
        ),
        aioresponses() as mocked,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": MODE_MANUAL}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == MODE_MANUAL

        # Invalid timezone
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Home Berlin",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_ELEVATION: 34.0,
                CONF_TIMEZONE: "Invalid/Zone",
                CONF_METHOD: "Ihtiyat",
                CONF_ASR_METHOD: "one_shadow_length",
                CONF_FAJR_MODE: "ihtiyat",
                CONF_PROFILE_TYPE: PROFILE_MOSQUE,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_TIMEZONE: "invalid_timezone"}

        # Rate-limit error recovery
        mocked.post(RE_DAY, status=429, headers={"Retry-After": "30"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Home Berlin",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_ELEVATION: 34.0,
                CONF_TIMEZONE: "Europe/Berlin",
                CONF_METHOD: "Ihtiyat",
                CONF_ASR_METHOD: "one_shadow_length",
                CONF_FAJR_MODE: "ihtiyat",
                CONF_PROFILE_TYPE: PROFILE_MOSQUE,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "rate_limited"}

        # Valid submission creates entry
        mocked.post(RE_DAY, payload=day_json)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Home Berlin",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_ELEVATION: 34.0,
                CONF_TIMEZONE: "Europe/Berlin",
                CONF_METHOD: "Ihtiyat",
                CONF_ASR_METHOD: "one_shadow_length",
                CONF_FAJR_MODE: "ihtiyat",
                CONF_PROFILE_TYPE: PROFILE_MOSQUE,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]
        assert entry.data[CONF_MODE] == MODE_MANUAL
        assert entry.data[CONF_METHOD] == "Ihtiyat"
        assert entry.data[CONF_ASR_METHOD] == "OneShadowLength"
        assert entry.data[CONF_FAJR_MODE] == "Ihtiyat"

        # Reconfigure manual entry to Diyanet
        mocked.post(RE_DAY, payload=day_json)
        reconf = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": entry.entry_id,
            },
        )
        assert reconf["type"] is FlowResultType.FORM
        assert reconf["step_id"] == MODE_MANUAL

        reconf_done = await hass.config_entries.flow.async_configure(
            reconf["flow_id"],
            {
                CONF_NAME: "Home Berlin Diyanet",
                CONF_LATITUDE: 52.52,
                CONF_LONGITUDE: 13.405,
                CONF_ELEVATION: 34.0,
                CONF_TIMEZONE: "Europe/Berlin",
                CONF_METHOD: "Diyanet",
                CONF_ASR_METHOD: "two_shadow_length",
                CONF_FAJR_MODE: "standard",
                CONF_PROFILE_TYPE: PROFILE_MOSQUE,
            },
        )
        assert reconf_done["type"] is FlowResultType.ABORT
        assert reconf_done["reason"] == "reconfigure_successful"
        assert entry.data[CONF_METHOD] == "Diyanet"
        assert entry.data[CONF_ASR_METHOD] == "TwoShadowLength"
        assert entry.data[CONF_FAJR_MODE] == "Standard"
        assert entry.title == "Home Berlin Diyanet"


async def test_options_flows_manual_and_mosque_sync(hass: HomeAssistant) -> None:
    """Test OptionsFlow steps for both manual mode and mosque sync mode."""
    manual_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Manual Mosque",
        data={
            CONF_MODE: MODE_MANUAL,
            CONF_NAME: "Manual Mosque",
            CONF_LATITUDE: 52.52,
            CONF_LONGITUDE: 13.405,
            CONF_ELEVATION: 34.0,
            CONF_TIMEZONE: "Europe/Berlin",
            CONF_METHOD: "Ihtiyat",
            CONF_ASR_METHOD: "OneShadowLength",
            CONF_FAJR_MODE: "Standard",
            CONF_PROFILE_TYPE: PROFILE_MOSQUE,
        },
        unique_id="manual_52.52_13.405_ihtiyat",
    )
    manual_entry.add_to_hass(hass)

    with patch(
        "custom_components.waqti.async_setup_entry",
        new=AsyncMock(return_value=True),
    ):
        # 1. Automation leads
        res = await hass.config_entries.options.async_init(manual_entry.entry_id)
        assert res["type"] is FlowResultType.MENU
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"next_step_id": "automation_leads"}
        )
        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                CONF_PRE_ADHAN_MINUTES: 15,
                CONF_PRE_IQAMAH_MINUTES: 7,
                CONF_SUHUR_WARNING_MINUTES: 45,
                CONF_SILENCE_MINUTES: 20,
            },
        )
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert manual_entry.options[CONF_PRE_ADHAN_MINUTES] == 15

        # 2. Calculation overrides
        res = await hass.config_entries.options.async_init(manual_entry.entry_id)
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"next_step_id": "calculation_overrides"}
        )
        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                CONF_METHOD: "Custom",
                CONF_ASR_METHOD: "two_shadow_length",
                CONF_FAJR_MODE: "ihtiyat",
                "fajr_angle": 18.5,
                "ishaa_angle": 16.5,
                "fajr_method": "Proportion45",
                "ishaa_method": "DiyanetFirstThirdNight",
                "end_ishaa_method": "HalfNight",
                "rounding": "Nearest",
                "date_adjustment": 1,
                "security_fajr": 2.0,
                "security_shuruk": -1.0,
                "security_dhuhr": 2.0,
                "security_asr": 2.0,
                "security_maghrib": 2.0,
                "security_ishaa": 1.0,
            },
        )
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert manual_entry.options[CONF_ASR_METHOD] == "TwoShadowLength"
        assert manual_entry.options[CONF_FAJR_MODE] == "Ihtiyat"
        assert manual_entry.options[CONF_OVERRIDES]["fajrAngle"] == 18.5
        assert manual_entry.options[CONF_OVERRIDES]["methodSecurity"]["maghreb"] == 2.0

        # 3. Iqamah rules (with invalid HH:MM recovery)
        res = await hass.config_entries.options.async_init(manual_entry.entry_id)
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"next_step_id": "iqamah_rules"}
        )
        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                "fajr_mode": "offset",
                "fajr_offset": 20,
                "fajr_fixed": "",
                "dhuhr_mode": "fixed",
                "dhuhr_offset": 15,
                "dhuhr_fixed": "bad_time",
                "asr_mode": "offset",
                "asr_offset": 15,
                "asr_fixed": "",
                "maghrib_mode": "offset",
                "maghrib_offset": 5,
                "maghrib_fixed": "",
                "ishaa_mode": "none",
                "ishaa_offset": 15,
                "ishaa_fixed": "",
            },
        )
        assert res["type"] is FlowResultType.FORM
        assert res["errors"] == {"dhuhr_fixed": "invalid_time_format"}

        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                "fajr_mode": "before_shuruk",
                "fajr_offset": 30,
                "fajr_fixed": "",
                "dhuhr_mode": "fixed",
                "dhuhr_offset": 15,
                "dhuhr_fixed": "12:30",
                "asr_mode": "offset",
                "asr_offset": 15,
                "asr_fixed": "",
                "maghrib_mode": "offset",
                "maghrib_offset": 5,
                "maghrib_fixed": "",
                "ishaa_mode": "none",
                "ishaa_offset": 15,
                "ishaa_fixed": "",
            },
        )
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert manual_entry.options[CONF_IQAMAH_RULES]["dhuhr"]["fixedTime"] == "12:30"

        # 4. Multi-shift Jumuah settings
        res = await hass.config_entries.options.async_init(manual_entry.entry_id)
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"next_step_id": "jumuah_settings"}
        )
        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                CONF_JUMUAH_ENABLED: True,
                CONF_JUMUAH_KHUTBAH_TIME: "13:15",
                CONF_JUMUAH_IQAMAH_TIME: "13:45",
                CONF_JUMUAH_2_ENABLED: True,
                CONF_JUMUAH_2_KHUTBAH_TIME: "14:00",
                CONF_JUMUAH_2_IQAMAH_TIME: "14:30",
            },
        )
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert manual_entry.options[CONF_JUMUAH][CONF_JUMUAH_ENABLED] is True
        assert manual_entry.options[CONF_JUMUAH][CONF_JUMUAH_2_ENABLED] is True

        # 5. Ramadan & Eid special prayers (invalid format recovery -> valid save)
        res = await hass.config_entries.options.async_init(manual_entry.entry_id)
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"next_step_id": "special_prayers"}
        )
        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                CONF_TARAWEEH_TIME: "25:99",
                CONF_QIYAM_TIME: "03:30",
                CONF_EID_FITR_DATE: "not-a-date",
                CONF_EID_FITR_SALAH_TIME: "08:00",
            },
        )
        assert res["type"] is FlowResultType.FORM
        errors = res["errors"]
        assert errors is not None
        assert errors[CONF_TARAWEEH_TIME] == "invalid_time_format"
        assert errors[CONF_EID_FITR_DATE] == "invalid_date_format"

        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                CONF_TARAWEEH_TIME: "21:30",
                CONF_QIYAM_TIME: "03:30",
                CONF_EID_FITR_DATE: "2027-03-10",
                CONF_EID_FITR_SALAH_TIME: "08:00",
            },
        )
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert manual_entry.options[CONF_SPECIAL_PRAYERS][CONF_TARAWEEH_TIME] == "21:30"
        assert manual_entry.options[CONF_SPECIAL_PRAYERS][CONF_EID_FITR_DATE] == "2027-03-10"

    # Mosque Sync OptionsFlow goes straight to automation_leads
    mosque_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Synced Mosque",
        data={CONF_MODE: MODE_MOSQUE_SYNC, CONF_MOSQUE_SLUG: "al-salam-berlin"},
        unique_id="mosque_al-salam-berlin",
    )
    mosque_entry.add_to_hass(hass)
    with patch("custom_components.waqti.async_setup_entry", new=AsyncMock(return_value=True)):
        res = await hass.config_entries.options.async_init(mosque_entry.entry_id)
        assert res["type"] is FlowResultType.FORM
        assert res["step_id"] == "automation_leads"
        res = await hass.config_entries.options.async_configure(
            res["flow_id"],
            {
                CONF_PRE_ADHAN_MINUTES: 10,
                CONF_PRE_IQAMAH_MINUTES: 5,
                CONF_PRE_IQAMAH_COUNTDOWN_SECONDS: 90,
                CONF_IMSAK_OFFSET_MINUTES: 12,
                CONF_SUHUR_WARNING_MINUTES: 30,
                CONF_SILENCE_MINUTES: 12,
            },
        )
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert mosque_entry.options[CONF_SILENCE_MINUTES] == 12
        assert mosque_entry.options[CONF_IMSAK_OFFSET_MINUTES] == 12
        assert mosque_entry.options[CONF_PRE_IQAMAH_COUNTDOWN_SECONDS] == 90

        # Reconfigure mosque_sync entry to another mosque slug
        mosque_v2 = build_sample_mosque_record(
            slug="bilal-mosque-munich", name="Bilal Mosque Munich"
        )
        day_json = build_sample_day(date(2026, 12, 4))
        with aioresponses() as mocked:
            mocked.get(RE_MOSQUE, payload=mosque_v2)
            mocked.post(RE_DAY, payload=day_json)
            reconf = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": config_entries.SOURCE_RECONFIGURE,
                    "entry_id": mosque_entry.entry_id,
                },
            )
            assert reconf["type"] is FlowResultType.FORM
            assert reconf["step_id"] == MODE_MOSQUE_SYNC
            reconf_done = await hass.config_entries.flow.async_configure(
                reconf["flow_id"],
                {
                    CONF_MOSQUE_IDENTIFIER: "bilal-mosque-munich",
                    CONF_SEARCH_QUERY: "",
                    CONF_LATITUDE: 48.1351,
                    CONF_LONGITUDE: 11.5820,
                    CONF_RADIUS_KM: 25.0,
                },
            )
            assert reconf_done["type"] is FlowResultType.ABORT
            assert reconf_done["reason"] == "reconfigure_successful"
            assert mosque_entry.data[CONF_MOSQUE_SLUG] == "bilal-mosque-munich"
            assert mosque_entry.title == "Bilal Mosque Munich"
