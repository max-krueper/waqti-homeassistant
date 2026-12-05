"""Shared pytest fixtures for the Waqti integration tests."""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import custom_components


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> None:
    """Enable loading custom_components/waqti during Home Assistant tests."""
    # Strip editable finder hooks so Home Assistant's loader only scans real directories.
    custom_components.__path__ = [p for p in custom_components.__path__ if Path(p).is_dir()]


def _zoned_event(
    day_date: date,
    hh: int,
    mm: int,
    tz_id: str,
    *,
    day_offset: int = 0,
    security: float = 0.0,
    elevation: float | None = -10.0,
    azimuth: float | None = 120.0,
) -> dict[str, Any]:
    tz = ZoneInfo(tz_id)
    target_date = day_date + timedelta(days=day_offset)
    local_dt = datetime.combine(target_date, time(hh, mm), tzinfo=tz)
    utc_dt = local_dt.astimezone(UTC)
    offset_td = local_dt.utcoffset() or timedelta(0)
    offset_hours, offset_rem = divmod(int(offset_td.total_seconds()), 3600)
    offset_mins = abs(offset_rem) // 60
    offset_str = f"{offset_hours:+03d}:{offset_mins:02d}"
    solar = (
        {"azimuth": azimuth, "elevation": elevation, "hourAngle": 180.0}
        if elevation is not None and azimuth is not None
        else None
    )
    return {
        "local": local_dt.strftime("%Y-%m-%dT%H:%M"),
        "instant": utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rawInstant": utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "offset": offset_str,
        "security": security,
        "adjustment": 0,
        "alternative": False,
        "transition": False,
        "validity": "Valid",
        "enableSecurity": True,
        "rawSolarPosition": solar,
        "solarPosition": solar,
    }


def build_sample_day(
    day_date: date,
    *,
    hijri_year: int = 1448,
    hijri_month: int = 6,
    hijri_day: int = 24,
    method: str = "Ihtiyat",
    asr_method: str = "OneShadowLength",
    fajr_mode: str = "Ihtiyat",
    timezone_id: str = "Europe/Berlin",
    combine_ishaa: bool = False,
) -> dict[str, Any]:
    """Build a PrayerTimes JSON dict matching live api.waqti.app/v1 output."""
    next_hijri_day = hijri_day + 1
    next_hijri_month = hijri_month
    next_hijri_year = hijri_year
    if next_hijri_day > 30:
        next_hijri_day = 1
        next_hijri_month += 1
        if next_hijri_month > 12:
            next_hijri_month = 1
            next_hijri_year += 1

    return {
        "date": day_date.isoformat(),
        "hijriDate": {"year": hijri_year, "month": hijri_month, "day": hijri_day},
        "hijriDateAfterMaghrib": {
            "year": next_hijri_year,
            "month": next_hijri_month,
            "day": next_hijri_day,
        },
        "astroTimes": None,
        "nightLength": "PT13H44M24S",
        "timezone": timezone_id,
        "fajr": _zoned_event(day_date, 5, 43, timezone_id, elevation=-19.44, azimuth=101.49),
        "fajrCertain": _zoned_event(day_date, 5, 54, timezone_id, elevation=-18.0, azimuth=103.31),
        "shuruk": _zoned_event(day_date, 7, 52, timezone_id, security=-1.0, elevation=-1.59),
        "duha": _zoned_event(day_date, 8, 45, timezone_id, elevation=4.47),
        "istiwa": _zoned_event(day_date, 11, 49, timezone_id, elevation=15.22),
        "dhuhr": _zoned_event(day_date, 12, 6, timezone_id, security=2.0, elevation=15.20),
        "asr": _zoned_event(day_date, 13, 40, timezone_id, security=2.0, elevation=11.92),
        "asrTwoShadowLength": _zoned_event(
            day_date, 14, 11, timezone_id, security=2.0, elevation=9.78
        ),
        "asrEnd": _zoned_event(day_date, 15, 6, timezone_id, elevation=4.55),
        "maghrib": _zoned_event(day_date, 16, 2, timezone_id, security=2.0, elevation=-1.72),
        "ishaa": _zoned_event(day_date, 17, 57, timezone_id, elevation=-17.44),
        "endIshaa": _zoned_event(day_date, 22, 51, timezone_id, elevation=-57.35),
        "halfNight": _zoned_event(day_date, 22, 51, timezone_id, elevation=-57.35),
        "firstThirdNight": _zoned_event(day_date, 20, 34, timezone_id, elevation=-41.23),
        "firstThirdShuruk": _zoned_event(day_date, 3, 18, timezone_id, elevation=-41.19),
        "thirdNight": _zoned_event(day_date, 1, 9, timezone_id, day_offset=1, elevation=-56.77),
        "dayBreak": _zoned_event(day_date, 0, 0, timezone_id, elevation=None, azimuth=None),
        "sunshine": "PT8H6M38.994084071S",
        "fasting": "PT10H16M40.777823143S",
        "sleeping": "PT11H47M53.419050623S",
        "adjustment": {"fajr": 0, "shuruk": 0, "dhuhr": 0, "asr": 0, "maghreb": 0, "ishaa": 0},
        "security": {
            "fajr": 0.0,
            "shuruk": -1.0,
            "dhuhr": 2.0,
            "asr": 2.0,
            "maghreb": 2.0,
            "ishaa": 0.0,
        },
        "method": method,
        "asrMethod": asr_method,
        "fajrMode": fajr_mode,
        "lowestCulmination": -59.69,
        "lowestCulminationYear": -14.05,
        "highestCulmination": 15.21,
        "highestCulminationYear": 60.91,
        "sunNoonShadowLength": 7678.88,
        "maghribElevationOffsetSeconds": 111,
        "combineIshaa": combine_ishaa,
    }


def build_sample_month(
    year: int,
    month: int,
    *,
    hijri_year: int = 1448,
    hijri_month: int = 6,
    hijri_start_day: int = 21,
    method: str = "Ihtiyat",
    asr_method: str = "OneShadowLength",
    fajr_mode: str = "Ihtiyat",
    timezone_id: str = "Europe/Berlin",
    combine_ishaa: bool = False,
) -> list[dict[str, Any]]:
    """Build a full Gregorian month list of PrayerTimes JSON dicts."""
    num_days = calendar.monthrange(year, month)[1]
    items: list[dict[str, Any]] = []
    for day_num in range(1, num_days + 1):
        current_date = date(year, month, day_num)
        h_day = ((hijri_start_day + day_num - 2) % 30) + 1
        h_month = hijri_month + ((hijri_start_day + day_num - 2) // 30)
        h_year = hijri_year
        if h_month > 12:
            h_month = ((h_month - 1) % 12) + 1
            h_year += 1
        items.append(
            build_sample_day(
                current_date,
                hijri_year=h_year,
                hijri_month=h_month,
                hijri_day=h_day,
                method=method,
                asr_method=asr_method,
                fajr_mode=fajr_mode,
                timezone_id=timezone_id,
                combine_ishaa=combine_ishaa,
            )
        )
    return items


def build_sample_mosque_search_hit(
    *,
    slug: str = "al-salam-berlin",
    name: str = "Masjid As-Salam Berlin",
    city: str = "Berlin",
    country_code: str = "DE",
    base_method: str = "Ihtiyat",
) -> dict[str, Any]:
    """Build a sample mosque search hit JSON payload."""
    return {
        "id": slug,
        "name": name,
        "city": city,
        "countryCode": country_code,
        "latitude": 52.520011,
        "longitude": 13.405012,
        "elevationMeters": 34.0,
        "timezone": "Europe/Berlin",
        "baseMethod": base_method,
        "overrides": {"asrMethod": "OneShadowLength"},
        "iqamah": {},
        "jumuahSlots": [],
        "taraweehTime": None,
        "updatedAtEpochSeconds": 1796400000,
    }


SAMPLE_LOGO_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def build_sample_mosque_record(
    *,
    slug: str = "al-salam-berlin",
    name: str = "Masjid As-Salam Berlin",
    tv_code: int = 50421,
    base_method: str = "Ihtiyat",
    overrides: dict[str, Any] | None = None,
    updated_at_epoch_seconds: int = 1796400000,
    daily_overrides: dict[str, Any] | None = None,
    include_logo: bool = True,
) -> dict[str, Any]:
    """Build a sample public mosque profile JSON payload."""
    return {
        "id": "11111111-2222-3333-4444-555555555555",
        "unusedTopLevelField": "ignored",
        "tvCode": tv_code,
        "slug": slug,
        "isClaimed": True,
        "name": name,
        "officialName": f"{name} e.V.",
        "arabicName": "مسجد السلام",
        "umbrellaOrganization": "DITIB",
        "city": "Berlin",
        "countryCode": "DE",
        "website": "https://masjid-berlin.example.org",
        "donationUrl": "https://masjid-berlin.example.org/donate",
        "womenArea": "YES",
        "latitude": 52.520011,
        "longitude": 13.405012,
        "elevationMeters": 34.0,
        "timezone": "Europe/Berlin",
        "boundNorthWestLat": 52.54,
        "boundNorthWestLon": 13.38,
        "boundSouthEastLat": 52.50,
        "boundSouthEastLon": 13.43,
        "boundingDistanceKm": 2.5,
        "baseMethod": base_method,
        "overrides": overrides if overrides is not None else {"fajrMode": "Ihtiyat"},
        "scheduleDesign": {
            "iqamah": {
                "fajr": {"mode": "before_shuruk", "offsetMinutes": 35, "ramadanOffsetMinutes": 25},
                "dhuhr": {"mode": "fixed", "fixedTime": "12:30", "minBufferMinutes": 10},
                "asr": {"mode": "round_up", "roundStepMinutes": 15, "minBufferMinutes": 10},
                "maghrib": {"mode": "offset", "offsetMinutes": 5, "ramadanOffsetMinutes": 10},
                "ishaa": {"mode": "offset", "offsetMinutes": 15},
            },
            "jumuahSlots": [
                {
                    "id": "jumuah-1",
                    "label": "1st Jumu'ah",
                    "khutbahTime": "13:00",
                    "iqamahTime": "13:30",
                    "languages": ["Arabic", "German"],
                    "imamOrNote": "Main hall",
                },
                {
                    "id": "jumuah-2",
                    "label": "2nd Jumu'ah",
                    "khutbahTime": "13:45",
                    "iqamahTime": "14:15",
                    "languages": ["Turkish", "German"],
                    "imamOrNote": "Side hall",
                },
            ],
            "eidPrayers": [
                {
                    "id": "eid-1",
                    "type": "fitr",
                    "label": "Eid al-Fitr",
                    "takbiratTime": "07:30",
                    "salahTime": "08:00",
                    "dateIso": "2027-03-10",
                    "languages": ["Arabic", "German"],
                    "note": "Outdoor courtyard if dry",
                }
            ],
            "taraweehTime": "21:30",
            "facilities": ["friday_prayer", "womens_space", "wudu_area"],
            "announcements": [
                {
                    "id": "ann-urgent-1",
                    "title": "Janaza Prayer Notice",
                    "body": "Janaza prayer today after Dhuhr in the main prayer hall.",
                    "pinned": True,
                    "urgent": True,
                    "category": "janaza",
                    "startsAtIso": "2026-12-01",
                    "expiresAtIso": "2026-12-20",
                },
                {
                    "id": "ann-expired-1",
                    "title": "Summer Picnic",
                    "body": "Expired announcement should be hidden.",
                    "pinned": False,
                    "urgent": False,
                    "startsAtIso": "2026-07-01",
                    "expiresAtIso": "2026-07-15",
                },
            ],
            "khutbah": {
                "khatibName": "Imam Ahmad",
                "topic": "Patience and Gratitude in Winter",
                "dateIso": "2026-12-04",
                "notes": "Khutbah in Arabic & German",
            },
            "printSettings": {
                "logoBase64": f"data:image/png;base64,{SAMPLE_LOGO_PNG_B64}"
                if include_logo
                else None,
                "imsakOffsetMinutes": 10,
                "qiyamTime": "03:30",
                "primaryColorHex": "#0F766E",
                "accentColorHex": "#D97706",
                "zakatAlFitrNote": "12 EUR per person",
                "fidyahNote": "6 EUR per missed day",
            },
            "extraMetadata": {
                "ignoredFlag": True,
            },
            "dailyOverrides": daily_overrides or {},
            "displaySettings": {
                "silenceDurationMinutes": 15,
                "preIqamahCountdownSeconds": 120,
                "audioChimeMode": "iqamah_only",
            },
        },
        "isPublished": True,
        "isVerified": True,
        "updatedAtEpochSeconds": updated_at_epoch_seconds,
        "createdAtEpochSeconds": 1700000000,
    }
