"""Runtime state dataclasses and date/timezone utilities for the Waqti integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date as dt_date
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .api import (
    DailyPrayerTimes,
    HijriDate,
    MosqueAnnouncement,
    MosqueKhutbahDetails,
    MosqueProfile,
    local_hhmm_to_utc,
    parse_hhmm,
)

_LOGGER = logging.getLogger(__name__)


def resolve_zoneinfo(tz_id: str, fallback_tz_id: str | None = None) -> ZoneInfo:
    """Resolve an IANA timezone string safely with fallback instead of raising."""
    try:
        return ZoneInfo(tz_id)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        _LOGGER.warning(
            "Invalid timezone '%s'; falling back to '%s'",
            tz_id,
            fallback_tz_id or "UTC",
        )
        if fallback_tz_id:
            try:
                return ZoneInfo(fallback_tz_id)
            except (ZoneInfoNotFoundError, KeyError, ValueError):
                pass
        return ZoneInfo("UTC")


def resolve_taraweeh_datetime(day: DailyPrayerTimes, taraweeh_hhmm: str) -> datetime | None:
    """Resolve local HH:MM Taraweeh time, rolling post-midnight starts past Maghrib."""
    t_dt = local_hhmm_to_utc(day.date, taraweeh_hhmm, day.timezone)
    parsed = parse_hhmm(taraweeh_hhmm)
    if (
        t_dt is not None
        and parsed is not None
        and parsed.hour < 12
        and day.maghrib.is_valid
        and t_dt < day.maghrib.instant
    ):
        rolled = local_hhmm_to_utc(day.date + timedelta(days=1), taraweeh_hhmm, day.timezone)
        if rolled is not None:
            return rolled
    return t_dt


def month_key(year: int, month: int) -> str:
    """Return canonical YYYY-MM cache key for a Gregorian month."""
    return f"{year:04d}-{month:02d}"


def next_month(year: int, month: int) -> tuple[int, int]:
    """Return (year, month) for the Gregorian month following (year, month)."""
    return (year + 1, 1) if month == 12 else (year, month + 1)


def prev_month(year: int, month: int) -> tuple[int, int]:
    """Return (year, month) for the Gregorian month preceding (year, month)."""
    return (year - 1, 12) if month == 1 else (year, month - 1)


@dataclass(slots=True)
class WaqtiCoordinatorData:
    """Data snapshot held by WaqtiDataUpdateCoordinator."""

    mosque_profile: MosqueProfile | None
    months_cache: dict[str, dict[str, DailyPrayerTimes]]
    last_sync_utc: datetime
    config_signature: str


@dataclass(slots=True)
class WaqtiScheduledEvent:
    """Single point-in-time prayer or congregation event."""

    instant: datetime
    event_type: str
    prayer: str
    local_time: str
    extra: dict[str, Any] | None = None
    prayer_date: str | None = None
    prayer_weekday: int | None = None


@dataclass(slots=True, frozen=True)
class ResolvedJumuahShift:
    """Resolved Friday Jumu'ah timing shift for display and calendar."""

    shift_number: int
    label: str
    khutbah: datetime
    iqamah: datetime
    languages: tuple[str, ...]
    imam_or_note: str | None


@dataclass(slots=True, frozen=True)
class ResolvedEidPrayer:
    """Resolved upcoming Eid prayer timing."""

    eid_type: str
    label: str
    date: dt_date
    takbirat: datetime | None
    salah: datetime
    languages: tuple[str, ...]
    note: str | None


@dataclass(slots=True)
class WaqtiComputedState:
    """Resolved current state derived from cached schedules and current UTC instant."""

    now_utc: datetime
    today: DailyPrayerTimes
    tomorrow: DailyPrayerTimes | None
    mosque_profile: MosqueProfile | None
    iqamah_times: dict[str, datetime | None]
    tomorrow_iqamah_times: dict[str, datetime | None]
    jumuah_khutbah: datetime | None
    jumuah_iqamah: datetime | None
    jumuah_shifts: tuple[ResolvedJumuahShift, ...]
    imsak_time: datetime
    imsak_offset_minutes: int
    taraweeh_time: datetime | None
    qiyam_time: datetime | None
    next_eid_prayer: ResolvedEidPrayer | None
    eid_prayers_resolved: tuple[ResolvedEidPrayer, ...]
    active_announcements: tuple[MosqueAnnouncement, ...]
    urgent_announcement_active: bool
    khutbah_details: MosqueKhutbahDetails | None
    current_prayer: str
    next_prayer: str
    next_prayer_time: datetime | None
    next_iqamah_time: datetime | None
    active_hijri_date: HijriDate
    prohibited_prayer_time: bool
    prohibited_reason: str | None
    fasting_active: bool
    ramadan_active: bool
    congregation_window: bool
    qibla_bearing: float
    qibla_distance_km: float
    day_after_tomorrow: DailyPrayerTimes | None = None
    day_after_tomorrow_iqamah_times: dict[str, datetime | None] = field(default_factory=dict)
