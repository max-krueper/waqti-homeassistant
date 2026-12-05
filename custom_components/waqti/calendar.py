"""Calendar platform for Waqti prayer, Jumu'ah, Ramadan, and Eid schedules."""

from __future__ import annotations

import re
from datetime import date as dt_date
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import WaqtiConfigEntry
from .api import DailyPrayerTimes, local_hhmm_to_utc
from .const import ADHAN_PRAYERS
from .coordinator import (
    WaqtiDataUpdateCoordinator,
    WaqtiScheduleEngine,
    resolve_taraweeh_datetime,
    resolve_zoneinfo,
)
from .entity import WaqtiEntity

PARALLEL_UPDATES = 0

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MAX_ONDEMAND_MONTH_FETCHES = 3

_PRAYER_TITLES: dict[str, str] = {
    "fajr": "Fajr",
    "dhuhr": "Dhuhr",
    "asr": "Asr",
    "maghrib": "Maghrib",
    "ishaa": "Ishaa",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaqtiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Waqti prayer calendar entity from a config entry."""
    runtime = entry.runtime_data
    async_add_entities(
        [
            WaqtiPrayerCalendarEntity(
                entry=entry,
                coordinator=runtime.coordinator,
                schedule_engine=runtime.schedule_engine,
            )
        ]
    )


def _clamp_end(start: datetime, candidate_end: datetime) -> datetime:
    """Guarantee minimum calendar event duration accepted by Home Assistant."""
    return max(start + timedelta(minutes=5), candidate_end)


class WaqtiPrayerCalendarEntity(WaqtiEntity, CalendarEntity):
    """Calendar entity surfacing daily prayers, Iqamah, Jumu'ah, Taraweeh, and Eid."""

    _attr_translation_key = "prayer_calendar"

    def __init__(
        self,
        entry: WaqtiConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
        schedule_engine: WaqtiScheduleEngine,
    ) -> None:
        super().__init__(entry, coordinator, schedule_engine, "prayer_calendar")
        mosque = coordinator.data.mosque_profile if coordinator.data else None
        primary_color = mosque.primary_color_hex if mosque else None
        self._attr_initial_color = (
            primary_color if primary_color and _HEX_COLOR_RE.match(primary_color) else "#0F766E"
        )

    def _location_label(self) -> str:
        mosque = self.coordinator.data.mosque_profile if self.coordinator.data else None
        if mosque is not None:
            return f"{mosque.name} ({mosque.city})" if mosque.city else mosque.name
        return self.entry.title

    def _build_daily_prayer_events(
        self, day: DailyPrayerTimes, tz: ZoneInfo, location: str, silence_min: int
    ) -> list[CalendarEvent]:
        iqamah_map = self.schedule_engine.compute_iqamah_map(day)
        events: list[CalendarEvent] = []
        date_iso = day.date.isoformat()

        for slot in ADHAN_PRAYERS:
            adhan_ev = day.get_slot(slot)
            if adhan_ev is None:
                continue
            start_local = adhan_ev.instant.astimezone(tz)
            iq_dt = iqamah_map.get(slot)
            if iq_dt is not None:
                end_utc = iq_dt + timedelta(minutes=silence_min)
                desc = (
                    f"Adhan {start_local.strftime('%H:%M')} · "
                    f"Iqamah {iq_dt.astimezone(tz).strftime('%H:%M')} ({day.method})"
                )
            else:
                end_utc = adhan_ev.instant + timedelta(minutes=15)
                desc = f"Adhan {start_local.strftime('%H:%M')} ({day.method})"
            events.append(
                CalendarEvent(
                    start=start_local,
                    end=_clamp_end(start_local, end_utc.astimezone(tz)),
                    summary=f"{_PRAYER_TITLES.get(slot, slot.capitalize())} Prayer",
                    description=desc,
                    location=location,
                    uid=f"{date_iso}_{slot}",
                )
            )

        shuruk_start = day.shuruk.instant.astimezone(tz)
        events.append(
            CalendarEvent(
                start=shuruk_start,
                end=_clamp_end(shuruk_start, day.duha.instant.astimezone(tz)),
                summary="Shuruk (Sunrise)",
                description=f"Sunrise at {shuruk_start.strftime('%H:%M')}",
                location=location,
                uid=f"{date_iso}_shuruk",
            )
        )
        return events

    def _build_jumuah_events(
        self, day: DailyPrayerTimes, tz: ZoneInfo, location: str, silence_min: int
    ) -> list[CalendarEvent]:
        if day.date.weekday() != 4:
            return []
        date_iso = day.date.isoformat()
        events: list[CalendarEvent] = []
        for shift in self.schedule_engine.compute_jumuah_shifts_for_date(day.date, day.timezone):
            k_local = shift.khutbah.astimezone(tz)
            i_local = shift.iqamah.astimezone(tz)
            end_local = _clamp_end(
                k_local, (shift.iqamah + timedelta(minutes=silence_min)).astimezone(tz)
            )
            details = [
                f"Khutbah {k_local.strftime('%H:%M')}",
                f"Iqamah {i_local.strftime('%H:%M')}",
            ]
            if shift.languages:
                details.append(f"Languages: {', '.join(shift.languages)}")
            if shift.imam_or_note:
                details.append(shift.imam_or_note)
            events.append(
                CalendarEvent(
                    start=k_local,
                    end=end_local,
                    summary=shift.label,
                    description=" · ".join(details),
                    location=location,
                    uid=f"{date_iso}_jumuah_{shift.shift_number}",
                )
            )
        return events

    def _build_ramadan_events(
        self, day: DailyPrayerTimes, tz: ZoneInfo, location: str
    ) -> list[CalendarEvent]:
        t_hhmm, q_hhmm, is_manual_sp = self.schedule_engine.resolve_taraweeh_and_qiyam_hhmm()
        is_ramadan_night = day.hijri_date.is_ramadan or day.hijri_date_after_maghrib.is_ramadan
        date_iso = day.date.isoformat()
        events: list[CalendarEvent] = []

        if t_hhmm and (is_ramadan_night or is_manual_sp):
            t_utc = resolve_taraweeh_datetime(day, t_hhmm)
            if t_utc is not None:
                t_local = t_utc.astimezone(tz)
                events.append(
                    CalendarEvent(
                        start=t_local,
                        end=t_local + timedelta(minutes=60),
                        summary="Taraweeh Prayer",
                        description=f"Taraweeh starting at {t_local.strftime('%H:%M')}",
                        location=location,
                        uid=f"{date_iso}_taraweeh",
                    )
                )
        if q_hhmm and (day.hijri_date.is_ramadan or is_manual_sp):
            q_utc = local_hhmm_to_utc(day.date, q_hhmm, day.timezone)
            if q_utc is not None:
                q_local = q_utc.astimezone(tz)
                events.append(
                    CalendarEvent(
                        start=q_local,
                        end=q_local + timedelta(minutes=45),
                        summary="Qiyam al-Layl",
                        description=f"Qiyam starting at {q_local.strftime('%H:%M')}",
                        location=location,
                        uid=f"{date_iso}_qiyam",
                    )
                )
        return events

    def _build_eid_events(
        self, day: DailyPrayerTimes, tz: ZoneInfo, location: str
    ) -> list[CalendarEvent]:
        date_iso = day.date.isoformat()
        events: list[CalendarEvent] = []
        for eid_item in self.schedule_engine.resolve_eid_prayers_for_date(
            day.date, day.timezone, day.hijri_date
        ):
            start_local = (eid_item.takbirat or eid_item.salah).astimezone(tz)
            end_local = _clamp_end(
                start_local, (eid_item.salah + timedelta(minutes=45)).astimezone(tz)
            )
            desc_parts = [f"Salah {eid_item.salah.astimezone(tz).strftime('%H:%M')}"]
            if eid_item.takbirat is not None:
                desc_parts.insert(
                    0, f"Takbirat {eid_item.takbirat.astimezone(tz).strftime('%H:%M')}"
                )
            if eid_item.note:
                desc_parts.append(eid_item.note)
            events.append(
                CalendarEvent(
                    start=start_local,
                    end=end_local,
                    summary=eid_item.label,
                    description=" · ".join(desc_parts),
                    location=location,
                    uid=f"{date_iso}_eid_{eid_item.eid_type}",
                )
            )
        return events

    def _build_events_for_day(self, day: DailyPrayerTimes) -> list[CalendarEvent]:
        """Build sorted CalendarEvent items for a single resolved prayer schedule day."""
        tz = resolve_zoneinfo(day.timezone, self.hass.config.time_zone)
        location = self._location_label()
        _, _, _, silence_min = self.schedule_engine.resolve_lead_minutes()

        events: list[CalendarEvent] = [
            *self._build_daily_prayer_events(day, tz, location, silence_min),
            *self._build_jumuah_events(day, tz, location, silence_min),
            *self._build_ramadan_events(day, tz, location),
            *self._build_eid_events(day, tz, location),
        ]
        events.sort(key=lambda item: (item.start_datetime_local, item.end_datetime_local))
        return events

    @property
    def event(self) -> CalendarEvent | None:
        """Return currently active or next upcoming Waqti prayer/mosque calendar event."""
        if self.coordinator.data is None:
            return None
        now_utc = dt_util.utcnow()
        tz = resolve_zoneinfo(self.coordinator.timezone_id, self.hass.config.time_zone)
        now_local = now_utc.astimezone(tz)
        today_local = now_local.date()

        candidates: list[CalendarEvent] = []
        for delta in (-1, 0, 1):
            day = self.schedule_engine.get_day_from_cache(today_local + timedelta(days=delta))
            if day is not None:
                candidates.extend(self._build_events_for_day(day))

        candidates.sort(key=lambda item: (item.start_datetime_local, item.end_datetime_local))
        for cal_ev in candidates:
            if cal_ev.start_datetime_local <= now_local < cal_ev.end_datetime_local:
                return cal_ev
        for cal_ev in candidates:
            if cal_ev.start_datetime_local > now_local:
                return cal_ev
        return None

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return all prayer, Jumu'ah, Ramadan, and Eid events within [start_date, end_date]."""
        tz = resolve_zoneinfo(self.coordinator.timezone_id, self.hass.config.time_zone)
        start_local = dt_util.as_local(start_date).astimezone(tz)
        end_local = dt_util.as_local(end_date).astimezone(tz)
        first_day = start_local.date() - timedelta(days=1)
        last_day = end_local.date() + timedelta(days=1)

        months_needed: list[tuple[int, int]] = []
        cursor = dt_date(first_day.year, first_day.month, 1)
        while cursor <= last_day:
            months_needed.append((cursor.year, cursor.month))
            cursor = (
                dt_date(cursor.year + 1, 1, 1)
                if cursor.month == 12
                else dt_date(cursor.year, cursor.month + 1, 1)
            )

        fetches = 0
        for req_year, req_month in months_needed:
            m_key = f"{req_year:04d}-{req_month:02d}"
            already_cached = bool(
                self.coordinator.data and self.coordinator.data.months_cache.get(m_key)
            )
            if not already_cached and fetches < _MAX_ONDEMAND_MONTH_FETCHES:
                fetches += 1
                await self.coordinator.async_ensure_month_cached(req_year, req_month)

        results: list[CalendarEvent] = []
        cur_day = first_day
        while cur_day <= last_day:
            day = self.schedule_engine.get_day_from_cache(cur_day)
            if day is not None:
                results.extend(
                    cal_ev
                    for cal_ev in self._build_events_for_day(day)
                    if (
                        cal_ev.end_datetime_local > start_local
                        and cal_ev.start_datetime_local < end_local
                    )
                )
            cur_day += timedelta(days=1)

        results.sort(key=lambda item: (item.start_datetime_local, item.end_datetime_local))
        return results
