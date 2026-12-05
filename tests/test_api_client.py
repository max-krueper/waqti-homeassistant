"""Unit tests for the zero-HA-dependency Waqti API client, models, and Qibla math."""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from pathlib import Path

import aiohttp
import pytest
from aioresponses import aioresponses

from custom_components.waqti.api import (
    CALCULATION_METHODS,
    DailyPrayerTimes,
    DailyTableOverride,
    IqamahRule,
    MosqueAnnouncement,
    MosqueProfile,
    WaqtiApiClient,
    WaqtiConnectionError,
    WaqtiNotFoundError,
    WaqtiRateLimitError,
    WaqtiValidationError,
    apply_daily_override,
    calculate_qibla_bearing,
    calculate_qibla_distance_km,
    compute_iqamah_datetime,
    decode_logo_data_uri,
    extract_mosque_identifier,
    parse_hhmm,
    parse_iso_duration_seconds,
    sanitize_calculation_method,
)

from .conftest import (
    build_sample_day,
    build_sample_month,
    build_sample_mosque_record,
    build_sample_mosque_search_hit,
)

API_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "waqti" / "api"


def test_api_package_has_no_homeassistant_imports() -> None:
    """Guarantee custom_components/waqti/api can be extracted to PyPI standalone."""
    for py_file in API_DIR.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("homeassistant")
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("homeassistant")


def test_method_sanitizer_and_identifier_extraction() -> None:
    """Test legacy calculation method aliases and mosque identifier extraction."""
    assert len(CALCULATION_METHODS) == 32
    assert sanitize_calculation_method("Unity2023") == "UnityThirdNight"
    assert sanitize_calculation_method("Ditib2023") == "Diyanet"
    assert sanitize_calculation_method("hanafi") == "Ihtiyat"
    assert sanitize_calculation_method("diyanet") == "Diyanet"
    assert sanitize_calculation_method("unknown_value") == "Mwl2007"
    assert sanitize_calculation_method(None) == "Mwl2007"

    assert extract_mosque_identifier("al-salam-berlin") == "al-salam-berlin"
    assert extract_mosque_identifier("50421") == "50421"
    assert (
        extract_mosque_identifier("https://www.waqti.app/mosques/al-salam-berlin?tab=schedule")
        == "al-salam-berlin"
    )
    assert (
        extract_mosque_identifier("https://waqti.app/de/mosques/al-salam-berlin/")
        == "al-salam-berlin"
    )
    with pytest.raises(WaqtiValidationError):
        extract_mosque_identifier("   ")


def test_iso_duration_and_qibla_geodesy() -> None:
    """Test ISO-8601 durations and WGS-84 Qibla bearing & distance calculations."""
    assert parse_iso_duration_seconds("PT13H44M24S") == 49464.0
    assert parse_iso_duration_seconds("PT8H6M38.5S") == pytest.approx(29198.5)
    assert parse_iso_duration_seconds("P1DT1H") == 90000.0
    assert parse_iso_duration_seconds(120) == 120.0
    assert parse_iso_duration_seconds(None) == 0.0
    assert parse_hhmm("13:30") is not None
    assert parse_hhmm("99:99") is None

    # Berlin -> Makkah (~136.5° SE, ~4128 km)
    bearing_berlin = calculate_qibla_bearing(52.52, 13.405)
    dist_berlin = calculate_qibla_distance_km(52.52, 13.405)
    assert 135.0 < bearing_berlin < 138.0
    assert 4100.0 < dist_berlin < 4155.0

    # New York -> Makkah (~58° ENE, ~10300 km)
    assert 57.0 < calculate_qibla_bearing(40.7128, -74.0060) < 60.0
    assert 10200.0 < calculate_qibla_distance_km(40.7128, -74.0060) < 10400.0

    # Jakarta -> Makkah (~295° WNW)
    assert 293.0 < calculate_qibla_bearing(-6.2088, 106.8456) < 297.0

    # Exactly at Kaaba -> 0.0
    assert calculate_qibla_bearing(21.422487, 39.826206) == 0.0
    assert calculate_qibla_distance_km(21.422487, 39.826206) == 0.0

    # Antipodal point fallback (around -21.422487, -140.173794)
    anti_dist = calculate_qibla_distance_km(-21.422487, -140.173794)
    assert 19900.0 < anti_dist < 20100.0


def test_all_iqamah_modes_and_daily_overrides() -> None:
    """Test all 6 Waqti Iqamah calculation rules and dailyOverrides."""
    raw_day = build_sample_day(date(2026, 12, 4), hijri_month=6, hijri_day=24)
    day = DailyPrayerTimes.from_api_dict(raw_day)

    # 1. offset (non-Ramadan vs Ramadan)
    maghrib_rule = IqamahRule(mode="offset", offset_minutes=5, ramadan_offset_minutes=10)
    assert compute_iqamah_datetime("maghrib", day, maghrib_rule) == datetime(
        2026, 12, 4, 15, 7, tzinfo=UTC
    )
    ramadan_day = DailyPrayerTimes.from_api_dict(
        build_sample_day(date(2026, 12, 4), hijri_month=9, hijri_day=5)
    )
    assert compute_iqamah_datetime("maghrib", ramadan_day, maghrib_rule) == datetime(
        2026, 12, 4, 15, 12, tzinfo=UTC
    )

    # 2. before_shuruk (Shuruk 07:52 local / 06:52Z - 35m = 06:17Z)
    fajr_rule = IqamahRule(mode="before_shuruk", offset_minutes=35)
    assert compute_iqamah_datetime("fajr", day, fajr_rule) == datetime(
        2026, 12, 4, 6, 17, tzinfo=UTC
    )

    # 3. fixed with minBufferMinutes clamp
    dhuhr_rule = (
        IqamahRule(mode="fixed", fixed_time="12:10", minBuffer_minutes=10)
        if False
        else IqamahRule(mode="fixed", fixed_time="12:10", min_buffer_minutes=10)
    )
    # Dhuhr adhan is 12:06 local (11:06Z); 12:10 < 12:06 + 10m (12:16), so clamped to 11:16Z
    assert compute_iqamah_datetime("dhuhr", day, dhuhr_rule) == datetime(
        2026, 12, 4, 11, 16, tzinfo=UTC
    )
    dhuhr_later = IqamahRule(mode="fixed", fixed_time="12:30", min_buffer_minutes=10)
    assert compute_iqamah_datetime("dhuhr", day, dhuhr_later) == datetime(
        2026, 12, 4, 11, 30, tzinfo=UTC
    )

    # 4. round_up (Asr 13:40 + 10m = 13:50 -> rounds up to 15m grid = 14:00 local = 13:00Z)
    asr_rule = IqamahRule(mode="round_up", round_step_minutes=15, min_buffer_minutes=10)
    assert compute_iqamah_datetime("asr", day, asr_rule) == datetime(2026, 12, 4, 13, 0, tzinfo=UTC)

    # 5. none / adhan_only
    assert compute_iqamah_datetime("ishaa", day, IqamahRule(mode="none")) is None
    assert compute_iqamah_datetime("ishaa", day, IqamahRule(mode="adhan_only")) is None

    # 6. dailyOverrides overrides both Adhan and Iqamah
    override = DailyTableOverride(dhuhr="12:15", dhuhr_iqamah="12:45")
    overridden_day = apply_daily_override(day, override)
    assert overridden_day.dhuhr.instant == datetime(2026, 12, 4, 11, 15, tzinfo=UTC)
    assert compute_iqamah_datetime("dhuhr", overridden_day, dhuhr_later, override) == datetime(
        2026, 12, 4, 11, 45, tzinfo=UTC
    )


async def test_client_v1_endpoints_and_error_handling() -> None:
    """Verify /v1 GET vs POST routing, headers, mosque sync, and error mapping."""
    day_payload = build_sample_day(date(2026, 12, 4))
    month_payload = build_sample_month(2026, 12)
    mosque_record = build_sample_mosque_record()
    mosque_hit = build_sample_mosque_search_hit()

    async with aiohttp.ClientSession() as session:
        client = WaqtiApiClient(
            session=session,
            user_agent="WaqtiHomeAssistant/0.1.0 (+https://www.waqti.app)",
        )
        with aioresponses() as mocked:
            # GET /v1/prayer/times (no overrides)
            mocked.get(
                "https://api.waqti.app/v1/prayer/times?elevation=34.0&latitude=52.52&longitude=13.405&method=Ihtiyat&timezone=Europe%2FBerlin",
                payload=day_payload,
            )
            day = await client.async_get_day_times(
                latitude=52.52,
                longitude=13.405,
                elevation=34.0,
                timezone="Europe/Berlin",
                method="Ihtiyat",
            )
            assert day.date == date(2026, 12, 4)
            assert day.hijri_date.year == 1448

            # POST /v1/prayer/times/month (with overrides)
            mocked.post(
                "https://api.waqti.app/v1/prayer/times/month",
                payload=month_payload,
            )
            month_days = await client.async_get_month_times(
                latitude=52.52,
                longitude=13.405,
                elevation=34.0,
                timezone="Europe/Berlin",
                year=2026,
                month=12,
                method="Ihtiyat",
                overrides={"asrMethod": "TwoShadowLength"},
            )
            assert len(month_days) == 31

            # GET mosques?format=sync and GET mosques/{slug}
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques?format=sync&lat=52.52&lon=13.405&radiusKm=25.0&size=25&sort=distance",
                payload=[mosque_hit],
            )
            hits = await client.async_search_mosques(lat=52.52, lon=13.405)
            assert len(hits) == 1
            assert hits[0].slug == "al-salam-berlin"

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                payload=mosque_record,
            )
            profile = await client.async_get_mosque("https://www.waqti.app/mosques/al-salam-berlin")
            assert profile.slug == "al-salam-berlin"
            assert profile.tv_code == 50421
            assert profile.has_custom_bounds is True
            # Ensure unknown extra fields are stripped in stored profile
            assert "extraMetadata" not in profile.raw_payload["scheduleDesign"]
            assert "unusedTopLevelField" not in profile.raw_payload

            # Error mappings: 404, 429, 400, 500
            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/missing",
                status=404,
            )
            with pytest.raises(WaqtiNotFoundError):
                await client.async_get_mosque("missing")

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=429,
                headers={"Retry-After": "60"},
            )
            with pytest.raises(WaqtiRateLimitError) as err_info:
                await client.async_get_mosque("al-salam-berlin")
            assert err_info.value.retry_after == 60

            mocked.post(
                "https://api.waqti.app/v1/prayer/times",
                status=400,
                body="Invalid coordinates",
            )
            with pytest.raises(WaqtiValidationError):
                await client.async_get_day_times(
                    latitude=999.0,
                    longitude=13.405,
                    timezone="Europe/Berlin",
                    overrides={"fajrAngle": 18.0},
                )

            mocked.get(
                "https://mosques.waqti.app/api/v1/mosques/al-salam-berlin",
                status=503,
            )
            with pytest.raises(WaqtiConnectionError):
                await client.async_get_mosque("al-salam-berlin")


def test_mosque_logo_announcements_khutbah_and_storage_sanitization() -> None:
    """Verify logo decoding safety, announcement active dates, and storage allowlisting."""
    raw = build_sample_mosque_record()
    profile = MosqueProfile.from_api_dict(raw)

    assert len(profile.jumuah_slots) == 2
    assert profile.jumuah_slots[1].label == "2nd Jumu'ah"
    assert profile.qiyam_time == "03:30"
    assert profile.imsak_offset_minutes == 10
    assert profile.zakat_al_fitr_note == "12 EUR per person"
    assert profile.khutbah is not None
    assert profile.khutbah.topic == "Patience and Gratitude in Winter"
    assert profile.women_area == "yes"
    assert "friday_prayer" in profile.facilities

    # Announcements date window filtering
    assert len(profile.announcements) == 2
    assert profile.announcements[0].is_active_on(date(2026, 12, 4)) is True
    assert profile.announcements[1].is_active_on(date(2026, 12, 4)) is False
    blank_ann = MosqueAnnouncement(id="empty", title="", body="")
    assert blank_ann.is_active_on(date(2026, 12, 4)) is False

    # Logo decoding + validation
    decoded = decode_logo_data_uri(profile.logo_data_uri)
    assert decoded is not None
    content_type, img_bytes = decoded
    assert content_type == "image/png"
    assert img_bytes.startswith(b"\x89PNG")

    assert decode_logo_data_uri(None) is None
    assert decode_logo_data_uri("data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=") is None
    assert decode_logo_data_uri("data:image/png;base64,not-valid-b64!!!") is None
    assert decode_logo_data_uri("data:image/png;base64,YWJjZA==") is None

    # Round-trip from sanitized storage keeps public fields while stripping unknown extras
    reloaded = MosqueProfile.from_api_dict(profile.to_storage_dict())
    assert reloaded.khutbah == profile.khutbah
    assert reloaded.logo_data_uri == profile.logo_data_uri
    assert "unusedTopLevelField" not in reloaded.raw_payload
    assert "extraMetadata" not in reloaded.raw_payload["scheduleDesign"]
