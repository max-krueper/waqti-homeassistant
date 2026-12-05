"""Timezone conversions, daily overrides, and mosque Iqamah time resolution."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import date as dt_date
from datetime import time as dt_time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import (
    DailyPrayerTimes,
    DailyTableOverride,
    IqamahRule,
    ZonedEventTime,
    parse_hhmm,
)

_OVERRIDE_IQAMAH_SLOTS: dict[str, str] = {
    "fajr": "fajr_iqamah",
    "dhuhr": "dhuhr_iqamah",
    "asr": "asr_iqamah",
    "maghrib": "maghrib_iqamah",
    "ishaa": "ishaa_iqamah",
}


def _safe_zoneinfo(timezone_id: str) -> ZoneInfo:
    """Resolve an IANA timezone string, falling back to UTC on invalid IDs."""
    try:
        return ZoneInfo(timezone_id)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return ZoneInfo("UTC")


def local_hhmm_to_utc(day_date: dt_date, hhmm: str, timezone_id: str) -> datetime | None:
    """Convert a local HH:MM string on day_date in timezone_id into a UTC datetime."""
    parsed_time = parse_hhmm(hhmm)
    if parsed_time is None:
        return None
    try:
        tz = ZoneInfo(timezone_id)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return None

    # Try standard/first fold first, then check fold=1 in case DST fall-back shifted the wall time.
    local_dt = datetime.combine(day_date, parsed_time, tzinfo=tz).replace(fold=0)
    utc_dt = local_dt.astimezone(UTC)
    round_trip = utc_dt.astimezone(tz)
    if (round_trip.hour, round_trip.minute) != (parsed_time.hour, parsed_time.minute):
        alt_utc = datetime.combine(day_date, parsed_time, tzinfo=tz).replace(fold=1).astimezone(UTC)
        alt_rt = alt_utc.astimezone(tz)
        if (alt_rt.hour, alt_rt.minute) == (parsed_time.hour, parsed_time.minute):
            return alt_utc
    return utc_dt


def _override_event_time(
    base: ZonedEventTime,
    day_date: dt_date,
    hhmm: str | None,
    timezone_id: str,
    *,
    after: datetime | None = None,
    before: datetime | None = None,
) -> ZonedEventTime:
    """Replace a ZonedEventTime's instant using a manual HH:MM override string."""
    if not hhmm:
        return base
    parsed = parse_hhmm(hhmm)
    utc_dt = local_hhmm_to_utc(day_date, hhmm, timezone_id)
    if parsed is None or utc_dt is None:
        return base

    # High-latitude Ishaa after 00:00 belongs to the next civil date (day_date + 1).
    if after is not None and parsed.hour < 12 and utc_dt <= after:
        utc_dt = local_hhmm_to_utc(day_date + timedelta(days=1), hhmm, timezone_id) or utc_dt
    # Subpolar summer Fajr (e.g. 23:50 in Russia) begins on the evening before day_date.
    elif before is not None and parsed.hour >= 12 and utc_dt >= before:
        utc_dt = local_hhmm_to_utc(day_date - timedelta(days=1), hhmm, timezone_id) or utc_dt

    local_dt = utc_dt.astimezone(_safe_zoneinfo(timezone_id))
    return replace(
        base,
        local=local_dt.strftime("%Y-%m-%dT%H:%M"),
        instant=utc_dt,
        raw_instant=utc_dt,
        alternative=True,
    )


def apply_daily_override(
    day: DailyPrayerTimes,
    override: DailyTableOverride | None,
) -> DailyPrayerTimes:
    """Apply mosque dailyOverrides Adhan adjustments onto a calculated day."""
    if override is None:
        return day

    shuruk_ev = _override_event_time(day.shuruk, day.date, override.shuruk, day.timezone)
    maghrib_ev = _override_event_time(day.maghrib, day.date, override.maghrib, day.timezone)
    return replace(
        day,
        fajr=_override_event_time(
            day.fajr,
            day.date,
            override.fajr,
            day.timezone,
            before=shuruk_ev.instant,
        ),
        shuruk=shuruk_ev,
        dhuhr=_override_event_time(day.dhuhr, day.date, override.dhuhr, day.timezone),
        asr=_override_event_time(day.asr, day.date, override.asr, day.timezone),
        maghrib=maghrib_ev,
        ishaa=_override_event_time(
            day.ishaa,
            day.date,
            override.ishaa,
            day.timezone,
            after=maghrib_ev.instant,
        ),
    )


def _resolve_iqamah_hhmm_utc(
    day: DailyPrayerTimes,
    slot: str,
    hhmm: str,
    adhan_utc: datetime,
) -> datetime | None:
    """Resolve local HH:MM Iqamah time across midnight for Ishaa (>00:00) and Fajr (<00:00)."""
    parsed = parse_hhmm(hhmm)
    utc_dt = local_hhmm_to_utc(day.date, hhmm, day.timezone)
    if parsed is None or utc_dt is None:
        return utc_dt

    if slot == "ishaa" and parsed.hour < 12 and utc_dt < adhan_utc:
        return local_hhmm_to_utc(day.date + timedelta(days=1), hhmm, day.timezone) or utc_dt
    if slot == "fajr" and parsed.hour >= 12 and day.shuruk.is_valid and utc_dt > day.shuruk.instant:
        return local_hhmm_to_utc(day.date - timedelta(days=1), hhmm, day.timezone) or utc_dt
    return utc_dt


def _resolve_manual_override_iqamah(
    day: DailyPrayerTimes,
    slot: str,
    override: DailyTableOverride | None,
    adhan_utc: datetime,
) -> datetime | None:
    """Return manual dailyOverride Iqamah datetime when configured for slot."""
    if override is None:
        return None
    attr_name = _OVERRIDE_IQAMAH_SLOTS.get(slot)
    manual_hhmm = getattr(override, attr_name, None) if attr_name else None
    if not manual_hhmm:
        return None
    return _resolve_iqamah_hhmm_utc(day, slot, manual_hhmm, adhan_utc)


def _effective_offset_minutes(day: DailyPrayerTimes, rule: IqamahRule) -> int:
    """Pick Ramadan-specific offset when active, otherwise standard offset minutes."""
    if day.hijri_date.is_ramadan and rule.ramadan_offset_minutes is not None:
        return rule.ramadan_offset_minutes
    return rule.offset_minutes if rule.offset_minutes is not None else 0


def _resolve_before_shuruk_iqamah(
    day: DailyPrayerTimes, slot: str, adhan_utc: datetime, offset_min: int
) -> datetime:
    if slot == "fajr":
        minutes_before = max(5, offset_min or 30)
        return max(adhan_utc, day.shuruk.instant - timedelta(minutes=minutes_before))
    return adhan_utc + timedelta(minutes=max(0, offset_min))


def _resolve_fixed_iqamah(
    day: DailyPrayerTimes,
    slot: str,
    rule: IqamahRule,
    adhan_utc: datetime,
    offset_min: int,
) -> datetime:
    if rule.fixed_time:
        fixed_utc = _resolve_iqamah_hhmm_utc(day, slot, rule.fixed_time, adhan_utc)
        if fixed_utc is not None:
            floor_utc = adhan_utc + timedelta(minutes=max(0, rule.min_buffer_minutes or 0))
            return max(fixed_utc, floor_utc)
    return adhan_utc + timedelta(minutes=max(0, offset_min))


def _resolve_round_up_iqamah(
    day: DailyPrayerTimes, rule: IqamahRule, adhan_utc: datetime, offset_min: int
) -> datetime:
    step = max(5, rule.round_step_minutes or 15)
    buffer_mins = (
        max(0, rule.min_buffer_minutes)
        if rule.min_buffer_minutes is not None
        else max(0, offset_min)
    )
    tz = _safe_zoneinfo(day.timezone)
    earliest_local = (adhan_utc + timedelta(minutes=buffer_mins)).astimezone(tz)
    minutes_since_midnight = (
        earliest_local.hour * 60 + earliest_local.minute + (1 if earliest_local.second > 0 else 0)
    )
    rounded_minutes = math.ceil(minutes_since_midnight / step) * step
    day_offset, rem_minutes = divmod(rounded_minutes, 1440)
    target_local = datetime.combine(
        earliest_local.date() + timedelta(days=day_offset),
        dt_time(hour=rem_minutes // 60, minute=rem_minutes % 60),
        tzinfo=tz,
    )
    return target_local.astimezone(UTC)


def compute_iqamah_datetime(
    slot: str,
    day: DailyPrayerTimes,
    rule: IqamahRule | None,
    override: DailyTableOverride | None = None,
) -> datetime | None:
    """Resolve the UTC Iqamah datetime for a prayer slot using Waqti Studio rules."""
    adhan_event = day.get_slot(slot)
    if adhan_event is None:
        return None
    adhan_utc = adhan_event.instant

    manual_utc = _resolve_manual_override_iqamah(day, slot, override, adhan_utc)
    if manual_utc is not None:
        return manual_utc
    if rule is None:
        return None

    mode = rule.mode.strip().lower()
    if mode in {"none", "adhan_only", "disabled"}:
        return None

    offset_min = _effective_offset_minutes(day, rule)
    if mode == "before_shuruk":
        return _resolve_before_shuruk_iqamah(day, slot, adhan_utc, offset_min)
    if mode == "fixed":
        return _resolve_fixed_iqamah(day, slot, rule, adhan_utc, offset_min)
    if mode == "round_up":
        return _resolve_round_up_iqamah(day, rule, adhan_utc, offset_min)
    return adhan_utc + timedelta(minutes=max(0, offset_min))
