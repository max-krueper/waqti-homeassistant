"""Zero-polling schedule engine emitting intraday Waqti state updates and prayer events."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from datetime import date as dt_date
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .api import (
    DailyPrayerTimes,
    EidPrayerSlot,
    HijriDate,
    IqamahRule,
    JumuahSlot,
    MosqueAnnouncement,
    MosqueProfile,
    ZonedEventTime,
    apply_daily_override,
    calculate_qibla_bearing,
    calculate_qibla_distance_km,
    compute_iqamah_datetime,
    local_hhmm_to_utc,
    parse_hhmm,
)
from .const import (
    ADHAN_PRAYERS,
    CONF_EID_ADHA_DATE,
    CONF_EID_ADHA_SALAH_TIME,
    CONF_EID_ADHA_TAKBIRAT_TIME,
    CONF_EID_FITR_DATE,
    CONF_EID_FITR_SALAH_TIME,
    CONF_EID_FITR_TAKBIRAT_TIME,
    CONF_IMSAK_OFFSET_MINUTES,
    CONF_IQAMAH_RULES,
    CONF_JUMUAH,
    CONF_JUMUAH_2_ENABLED,
    CONF_JUMUAH_2_IQAMAH_TIME,
    CONF_JUMUAH_2_KHUTBAH_TIME,
    CONF_JUMUAH_3_ENABLED,
    CONF_JUMUAH_3_IQAMAH_TIME,
    CONF_JUMUAH_3_KHUTBAH_TIME,
    CONF_JUMUAH_ENABLED,
    CONF_JUMUAH_IQAMAH_TIME,
    CONF_JUMUAH_KHUTBAH_TIME,
    CONF_PRE_ADHAN_MINUTES,
    CONF_PRE_IQAMAH_COUNTDOWN_SECONDS,
    CONF_PRE_IQAMAH_MINUTES,
    CONF_QIYAM_TIME,
    CONF_SILENCE_MINUTES,
    CONF_SPECIAL_PRAYERS,
    CONF_SUHUR_WARNING_MINUTES,
    CONF_TARAWEEH_TIME,
    DEFAULT_IMSAK_OFFSET_MINUTES,
    DEFAULT_PRE_ADHAN_MINUTES,
    DEFAULT_PRE_IQAMAH_COUNTDOWN_SECONDS,
    DEFAULT_PRE_IQAMAH_MINUTES,
    DEFAULT_SILENCE_MINUTES,
    DEFAULT_SUHUR_WARNING_MINUTES,
    DOMAIN,
    EVENT_TYPE_ADHAN,
    EVENT_TYPE_EID_SALAH,
    EVENT_TYPE_EID_TAKBIRAT,
    EVENT_TYPE_IFTAR,
    EVENT_TYPE_IMSAK,
    EVENT_TYPE_IQAMAH,
    EVENT_TYPE_JUMUAH_IQAMAH,
    EVENT_TYPE_JUMUAH_KHUTBAH,
    EVENT_TYPE_MOSQUE_ANNOUNCEMENT,
    EVENT_TYPE_PRE_ADHAN,
    EVENT_TYPE_PRE_IQAMAH,
    EVENT_TYPE_PRE_IQAMAH_COUNTDOWN,
    EVENT_TYPE_QIYAM,
    EVENT_TYPE_SUHUR_WARNING,
    EVENT_TYPE_TARAWEEH,
    EVENT_TYPE_THIRD_NIGHT_START,
    EVENT_WAQTI,
    IQAMAH_PRAYER_SLOTS,
    MAX_EVENT_STALENESS_SECONDS,
    MODE_MOSQUE_SYNC,
)
from .models import (
    ResolvedEidPrayer,
    ResolvedJumuahShift,
    WaqtiComputedState,
    WaqtiScheduledEvent,
    month_key,
    resolve_taraweeh_datetime,
    resolve_zoneinfo,
)

if TYPE_CHECKING:
    from .coordinator import WaqtiDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

_CURRENT_WINDOW_SLOTS: tuple[str, ...] = (
    "fajr",
    "shuruk",
    "duha",
    "istiwa",
    "dhuhr",
    "asr",
    "maghrib",
    "ishaa",
)
_NEXT_PRAYER_SLOTS: tuple[str, ...] = (
    "fajr",
    "shuruk",
    "dhuhr",
    "asr",
    "maghrib",
    "ishaa",
)
_EXTRA_JUMUAH_CONFIG: tuple[tuple[str, str, str, str, str, str, str], ...] = (
    (
        "jumuah-2",
        "2nd Jumu'ah",
        CONF_JUMUAH_2_ENABLED,
        CONF_JUMUAH_2_KHUTBAH_TIME,
        CONF_JUMUAH_2_IQAMAH_TIME,
        "13:45",
        "14:15",
    ),
    (
        "jumuah-3",
        "3rd Jumu'ah",
        CONF_JUMUAH_3_ENABLED,
        CONF_JUMUAH_3_KHUTBAH_TIME,
        CONF_JUMUAH_3_IQAMAH_TIME,
        "14:30",
        "15:00",
    ),
)


def _manual_iqamah_rules(entry: ConfigEntry) -> dict[str, IqamahRule]:
    """Parse local Iqamah rules from manual entry options."""
    raw = entry.options.get(CONF_IQAMAH_RULES) or {}
    return {
        slot: IqamahRule.from_api_dict(raw[slot])
        for slot in IQAMAH_PRAYER_SLOTS
        if isinstance(raw.get(slot), dict)
    }


def _iter_valid_slot_instants(
    days_and_slots: Iterable[tuple[DailyPrayerTimes | None, tuple[str, ...]]],
) -> list[tuple[str, datetime]]:
    """Collect (slot_name, utc_instant) pairs for all valid prayer slots across days."""
    markers: list[tuple[str, datetime]] = []
    for day_ref, slots in days_and_slots:
        if day_ref is None:
            continue
        for slot_name in slots:
            ev: ZonedEventTime | None = day_ref.get_slot(slot_name)
            if ev is not None and ev.is_valid:
                markers.append((slot_name, ev.instant))
    return markers


def _resolve_current_prayer(
    now_utc: datetime,
    yesterday: DailyPrayerTimes | None,
    today: DailyPrayerTimes,
    tomorrow: DailyPrayerTimes | None,
) -> str:
    """Determine active prayer window at now_utc across midnight boundaries."""
    markers = _iter_valid_slot_instants(
        (
            (yesterday, ("maghrib", "ishaa")),
            (today, _CURRENT_WINDOW_SLOTS),
            (tomorrow, ("fajr", "shuruk")),
        )
    )
    markers.sort(key=lambda item: item[1])
    current = "ishaa"
    for slot_name, slot_instant in markers:
        if now_utc >= slot_instant:
            current = slot_name
    return current


def _resolve_next_prayer(
    now_utc: datetime,
    today_date: dt_date,
    yesterday: DailyPrayerTimes | None,
    today: DailyPrayerTimes,
    tomorrow: DailyPrayerTimes | None,
    day_after: DailyPrayerTimes | None,
    jumuah_khutbah: datetime | None,
) -> tuple[str, datetime | None]:
    """Determine the next upcoming prayer slot name and UTC timestamp."""
    candidates = _iter_valid_slot_instants(
        (
            (yesterday, ("ishaa",)),
            (today, _NEXT_PRAYER_SLOTS),
            (tomorrow, _NEXT_PRAYER_SLOTS),
        )
    )
    if today_date.weekday() == 4 and jumuah_khutbah is not None and now_utc < jumuah_khutbah:
        candidates.append(("jumuah", jumuah_khutbah))
    if day_after is not None and day_after.fajr.is_valid:
        candidates.append(("fajr", day_after.fajr.instant))
    candidates.sort(key=lambda item: item[1])

    for name, instant in candidates:
        if instant > now_utc:
            return name, instant
    return "fajr", None


def _resolve_next_iqamah(
    now_utc: datetime,
    today_date: dt_date,
    iqamah_maps: tuple[dict[str, datetime | None], ...],
    day_after_iqamah: dict[str, datetime | None],
    jumuah_shifts: tuple[ResolvedJumuahShift, ...],
) -> datetime | None:
    """Return the earliest upcoming Iqamah timestamp across adjacent days and Jumu'ah."""
    candidates: list[datetime] = [
        dt for iq_map in iqamah_maps for dt in iq_map.values() if dt is not None and dt > now_utc
    ]
    if today_date.weekday() == 4:
        candidates.extend(shift.iqamah for shift in jumuah_shifts if shift.iqamah > now_utc)
    after_fajr = day_after_iqamah.get("fajr")
    if after_fajr is not None and after_fajr > now_utc:
        candidates.append(after_fajr)
    return min(candidates) if candidates else None


def _resolve_prohibited_window(
    now_utc: datetime, today: DailyPrayerTimes
) -> tuple[bool, str | None]:
    """Check whether now_utc falls inside a Makruh/Karahah prohibited prayer period."""
    windows = (
        ("sunrise", today.shuruk.instant, today.duha.instant),
        ("istiwa", today.istiwa.instant, today.dhuhr.instant),
        ("sunset", today.asr_end.instant, today.maghrib.instant),
    )
    for reason, start, end in windows:
        if start <= now_utc < end:
            return True, reason
    return False, None


def _is_fasting_active(now_utc: datetime, days: tuple[DailyPrayerTimes | None, ...]) -> bool:
    """Return True when now_utc falls within [Fajr, Maghrib) for any adjacent day."""
    return any(
        day is not None
        and day.fajr.is_valid
        and day.maghrib.is_valid
        and day.fajr.instant <= now_utc < day.maghrib.instant
        for day in days
    )


def _resolve_active_announcements(
    mosque_profile: MosqueProfile | None, today_date: dt_date
) -> tuple[tuple[MosqueAnnouncement, ...], bool]:
    """Filter and prioritize active mosque announcements for today_date."""
    if mosque_profile is None or not mosque_profile.announcements:
        return (), False
    filtered = [ann for ann in mosque_profile.announcements if ann.is_active_on(today_date)]
    filtered.sort(key=lambda ann: (not ann.urgent, not ann.pinned))
    active = tuple(filtered)
    return active, any(ann.urgent for ann in active)


def _day_has_active_congregation(
    now_utc: datetime,
    day_ref: DailyPrayerTimes | None,
    iqamah_map: dict[str, datetime | None],
    pre_adhan_min: int,
    silence_min: int,
) -> bool:
    """Return True if now_utc is inside [pre-Adhan, Iqamah + silence] for day_ref."""
    if day_ref is None:
        return False
    for slot in ADHAN_PRAYERS:
        adhan_event = day_ref.get_slot(slot)
        if adhan_event is None or not adhan_event.is_valid:
            continue
        iq_dt = iqamah_map.get(slot)
        win_start = adhan_event.instant - timedelta(minutes=pre_adhan_min)
        win_end = (iq_dt or adhan_event.instant) + timedelta(minutes=silence_min)
        if win_start <= now_utc < win_end:
            return True
    return False


class WaqtiScheduleEngine:
    """Zero-polling scheduler emitting intraday state transitions and exact prayer events."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self._entity_listeners: list[Callable[[], None]] = []
        self._event_listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self._timer_unsub: CALLBACK_TYPE | None = None
        self._coordinator_unsub: CALLBACK_TYPE | None = None
        self._last_processed_utc: datetime = dt_util.utcnow()
        self._fired_keys: set[tuple[str, str, int]] = set()
        self._last_state: WaqtiComputedState | None = None
        self._known_announcement_ids: set[str] | None = None

    def async_add_entity_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Subscribe an entity callback for intraday state boundary updates."""
        self._entity_listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._entity_listeners:
                self._entity_listeners.remove(listener)

        return _remove

    def async_add_event_listener(
        self, listener: Callable[[str, dict[str, Any]], None]
    ) -> CALLBACK_TYPE:
        """Subscribe EventEntity listener for exact prayer event emissions."""
        self._event_listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._event_listeners:
                self._event_listeners.remove(listener)

        return _remove

    @property
    def current_state(self) -> WaqtiComputedState | None:
        """Return latest computed state, computing on demand if coordinator has data."""
        if self._last_state is not None:
            return self._last_state
        if self.coordinator.data is not None:
            self._last_state = self.compute_state(dt_util.utcnow())
        return self._last_state

    @callback
    def async_start(self) -> None:
        """Start listening to coordinator refreshes and arm the next UTC boundary timer."""
        self._last_processed_utc = dt_util.utcnow()
        self._last_state = self.compute_state(self._last_processed_utc)
        self._known_announcement_ids = {ann.id for ann in self._last_state.active_announcements}
        self._coordinator_unsub = self.coordinator.async_add_listener(
            self._handle_coordinator_update
        )
        self._schedule_next(self._last_processed_utc)

    @callback
    def async_shutdown(self) -> None:
        """Cancel active point-in-time timers and coordinator listeners."""
        if self._timer_unsub is not None:
            self._timer_unsub()
            self._timer_unsub = None
        if self._coordinator_unsub is not None:
            self._coordinator_unsub()
            self._coordinator_unsub = None

    @callback
    def _emit_new_announcements(
        self, now_utc: datetime, active_announcements: tuple[MosqueAnnouncement, ...]
    ) -> None:
        new_ids = {ann.id for ann in active_announcements}
        if self._known_announcement_ids is not None:
            tz = resolve_zoneinfo(self.coordinator.timezone_id, self.hass.config.time_zone)
            local_str = now_utc.astimezone(tz).strftime("%Y-%m-%dT%H:%M")
            for ann in active_announcements:
                if ann.id in self._known_announcement_ids:
                    continue
                self._dispatch_event(
                    WaqtiScheduledEvent(
                        instant=now_utc,
                        event_type=EVENT_TYPE_MOSQUE_ANNOUNCEMENT,
                        prayer="announcement",
                        local_time=local_str,
                        extra={
                            "announcement_id": ann.id,
                            "title": ann.title,
                            "body": ann.body,
                            "urgent": ann.urgent,
                            "pinned": ann.pinned,
                            "category": ann.category,
                        },
                    )
                )
        self._known_announcement_ids = new_ids

    @callback
    def _handle_coordinator_update(self) -> None:
        now_utc = dt_util.utcnow()
        new_state = self.compute_state(now_utc)
        self._last_state = new_state
        self._emit_new_announcements(now_utc, new_state.active_announcements)
        self._process_due_events(now_utc)
        self._schedule_next(now_utc)
        for listener in list(self._entity_listeners):
            listener()

    def _synced_mosque_profile(self) -> MosqueProfile | None:
        """Return MosqueProfile when running in Mosque Sync mode with loaded data."""
        data = self.coordinator.data
        if self.coordinator.mode == MODE_MOSQUE_SYNC and data is not None:
            return data.mosque_profile
        return None

    def get_day_from_cache(self, target_date: dt_date) -> DailyPrayerTimes | None:
        """Return a cached DailyPrayerTimes with any mosque daily override applied."""
        data = self.coordinator.data
        if data is None:
            return None
        month_dict = data.months_cache.get(month_key(target_date.year, target_date.month), {})
        day = month_dict.get(target_date.isoformat())
        if day is None:
            return None
        if data.mosque_profile is not None:
            override = data.mosque_profile.daily_overrides.get(target_date.isoformat())
            day = apply_daily_override(day, override)
        return day

    def _resolve_iqamah_rules(self) -> dict[str, IqamahRule]:
        mosque = self._synced_mosque_profile()
        if mosque is not None:
            return mosque.iqamah
        return _manual_iqamah_rules(self.entry)

    def resolve_jumuah_slots(self) -> list[JumuahSlot]:
        """Return all configured Friday Jumu'ah shifts for synced or manual entry."""
        mosque = self._synced_mosque_profile()
        if mosque is not None and mosque.jumuah_slots:
            return list(mosque.jumuah_slots)
        jumuah_opt = self.entry.options.get(CONF_JUMUAH) or {}
        if not jumuah_opt.get(CONF_JUMUAH_ENABLED):
            return []
        slots: list[JumuahSlot] = [
            JumuahSlot(
                id="jumuah-1",
                label="1st Jumu'ah",
                khutbah_time=str(jumuah_opt.get(CONF_JUMUAH_KHUTBAH_TIME, "13:00")),
                iqamah_time=str(jumuah_opt.get(CONF_JUMUAH_IQAMAH_TIME, "13:30")),
            )
        ]
        for slot_id, label, enabled_key, kh_key, iq_key, def_kh, def_iq in _EXTRA_JUMUAH_CONFIG:
            if jumuah_opt.get(enabled_key):
                slots.append(
                    JumuahSlot(
                        id=slot_id,
                        label=label,
                        khutbah_time=str(jumuah_opt.get(kh_key, def_kh)),
                        iqamah_time=str(jumuah_opt.get(iq_key, def_iq)),
                    )
                )
        return slots

    def resolve_lead_minutes(self) -> tuple[int, int, int, int]:
        """Return (pre_adhan, pre_iqamah, suhur_warning, silence) lead times in minutes."""
        opts = self.entry.options
        mosque = self._synced_mosque_profile()
        default_silence = mosque.silence_duration_minutes if mosque else DEFAULT_SILENCE_MINUTES
        pre_adhan = int(opts.get(CONF_PRE_ADHAN_MINUTES, DEFAULT_PRE_ADHAN_MINUTES))
        pre_iqamah = int(opts.get(CONF_PRE_IQAMAH_MINUTES, DEFAULT_PRE_IQAMAH_MINUTES))
        suhur_warning = int(opts.get(CONF_SUHUR_WARNING_MINUTES, DEFAULT_SUHUR_WARNING_MINUTES))
        silence = int(opts.get(CONF_SILENCE_MINUTES, default_silence))
        return max(0, pre_adhan), max(0, pre_iqamah), max(0, suhur_warning), max(1, silence)

    def resolve_timing_extras(self) -> tuple[int, int]:
        """Return (imsak_offset_minutes, pre_iqamah_countdown_seconds)."""
        opts = self.entry.options
        mosque = self._synced_mosque_profile()
        default_imsak = mosque.imsak_offset_minutes if mosque else DEFAULT_IMSAK_OFFSET_MINUTES
        default_countdown = (
            mosque.pre_iqamah_countdown_seconds if mosque else DEFAULT_PRE_IQAMAH_COUNTDOWN_SECONDS
        )
        imsak_min = int(opts.get(CONF_IMSAK_OFFSET_MINUTES, default_imsak))
        countdown_sec = int(opts.get(CONF_PRE_IQAMAH_COUNTDOWN_SECONDS, default_countdown))
        return max(0, min(60, imsak_min)), max(0, min(300, countdown_sec))

    def resolve_taraweeh_and_qiyam_hhmm(self) -> tuple[str | None, str | None, bool]:
        """Return (taraweeh_hhmm, qiyam_hhmm, manual_configured)."""
        mosque = self._synced_mosque_profile()
        if mosque is not None:
            t_hhmm = mosque.taraweeh_time
            q_hhmm = mosque.qiyam_time
            return (
                t_hhmm if parse_hhmm(t_hhmm) is not None else None,
                q_hhmm if parse_hhmm(q_hhmm) is not None else None,
                False,
            )
        sp = self.entry.options.get(CONF_SPECIAL_PRAYERS) or {}
        t_raw = str(sp.get(CONF_TARAWEEH_TIME) or "").strip() or None
        q_raw = str(sp.get(CONF_QIYAM_TIME) or "").strip() or None
        return (
            t_raw if parse_hhmm(t_raw) is not None else None,
            q_raw if parse_hhmm(q_raw) is not None else None,
            True,
        )

    def resolve_eid_slots(self) -> list[EidPrayerSlot]:
        """Return configured Eid prayer definitions from Mosque Sync or Manual options."""
        mosque = self._synced_mosque_profile()
        if mosque is not None:
            return list(mosque.eid_prayers)

        sp = self.entry.options.get(CONF_SPECIAL_PRAYERS) or {}
        specs = (
            (
                "manual-eid-fitr",
                "fitr",
                "Eid al-Fitr",
                CONF_EID_FITR_SALAH_TIME,
                CONF_EID_FITR_TAKBIRAT_TIME,
                CONF_EID_FITR_DATE,
            ),
            (
                "manual-eid-adha",
                "adha",
                "Eid al-Adha",
                CONF_EID_ADHA_SALAH_TIME,
                CONF_EID_ADHA_TAKBIRAT_TIME,
                CONF_EID_ADHA_DATE,
            ),
        )
        slots: list[EidPrayerSlot] = []
        for slot_id, eid_type, label, salah_key, tak_key, date_key in specs:
            salah = str(sp.get(salah_key) or "").strip()
            if not salah or parse_hhmm(salah) is None:
                continue
            tak = str(sp.get(tak_key) or "").strip() or None
            slots.append(
                EidPrayerSlot(
                    id=slot_id,
                    eid_type=eid_type,
                    label=label,
                    takbirat_time=tak if parse_hhmm(tak) is not None else None,
                    salah_time=salah,
                    date_iso=str(sp.get(date_key) or "").strip() or None,
                )
            )
        return slots

    def _find_cached_date_for_hijri(
        self, month: int, day_num: int, reference_date: dt_date
    ) -> dt_date | None:
        """Locate the nearest Gregorian date matching a Hijri month/day in cached months."""
        data = self.coordinator.data
        if data is None:
            return None
        matches = sorted(
            day_obj.date
            for month_days in data.months_cache.values()
            for day_obj in month_days.values()
            if day_obj.hijri_date.month == month and day_obj.hijri_date.day == day_num
        )
        if not matches:
            return None
        return next((cand for cand in matches if cand >= reference_date), matches[0])

    @staticmethod
    def _build_resolved_eid(
        slot: EidPrayerSlot, target_date: dt_date, tz_id: str
    ) -> ResolvedEidPrayer | None:
        salah_utc = local_hhmm_to_utc(target_date, slot.salah_time, tz_id)
        if salah_utc is None:
            return None
        tak_utc = (
            local_hhmm_to_utc(target_date, slot.takbirat_time, tz_id)
            if slot.takbirat_time
            else None
        )
        return ResolvedEidPrayer(
            eid_type=slot.eid_type,
            label=slot.label,
            date=target_date,
            takbirat=tak_utc,
            salah=salah_utc,
            languages=slot.languages,
            note=slot.note,
        )

    def resolve_eid_prayers_for_date(
        self, target_date: dt_date, tz_id: str, day_hijri: HijriDate | None = None
    ) -> list[ResolvedEidPrayer]:
        """Resolve Eid prayers falling on target_date (exact dateIso or Hijri 10/1 & 12/10)."""
        resolved: list[ResolvedEidPrayer] = []
        for slot in self.resolve_eid_slots():
            matched_date: dt_date | None = None
            if slot.date_iso:
                try:
                    if dt_date.fromisoformat(slot.date_iso) == target_date:
                        matched_date = target_date
                except ValueError:
                    matched_date = None
            elif day_hijri is not None:
                is_fitr = slot.eid_type != "adha" and (day_hijri.month, day_hijri.day) == (10, 1)
                is_adha = slot.eid_type == "adha" and (day_hijri.month, day_hijri.day) == (12, 10)
                if is_fitr or is_adha:
                    matched_date = target_date
            if matched_date is None:
                continue
            eid_item = self._build_resolved_eid(slot, matched_date, tz_id)
            if eid_item is not None:
                resolved.append(eid_item)
        resolved.sort(key=lambda item: item.salah)
        return resolved

    def _resolve_all_eid_prayers(
        self, reference_date: dt_date, tz_id: str
    ) -> tuple[ResolvedEidPrayer, ...]:
        resolved: list[ResolvedEidPrayer] = []
        for slot in self.resolve_eid_slots():
            target_date: dt_date | None = None
            if slot.date_iso:
                try:
                    target_date = dt_date.fromisoformat(slot.date_iso)
                except ValueError:
                    target_date = None
            elif slot.eid_type == "adha":
                target_date = self._find_cached_date_for_hijri(12, 10, reference_date)
            else:
                target_date = self._find_cached_date_for_hijri(10, 1, reference_date)
            if target_date is None:
                continue
            eid_item = self._build_resolved_eid(slot, target_date, tz_id)
            if eid_item is not None:
                resolved.append(eid_item)
        resolved.sort(key=lambda item: item.salah)
        return tuple(resolved)

    def compute_iqamah_map(self, day: DailyPrayerTimes) -> dict[str, datetime | None]:
        """Compute resolved Iqamah UTC datetimes for all daily prayers on day."""
        data = self.coordinator.data
        rules = self._resolve_iqamah_rules()
        daily_override = (
            data.mosque_profile.daily_overrides.get(day.date.isoformat())
            if data is not None and data.mosque_profile is not None
            else None
        )
        return {
            slot: compute_iqamah_datetime(slot, day, rules.get(slot), daily_override)
            for slot in IQAMAH_PRAYER_SLOTS
        }

    def compute_jumuah_shifts_for_date(
        self, friday_date: dt_date, tz_id: str
    ) -> list[ResolvedJumuahShift]:
        """Resolve all Jumu'ah shifts on a specific Friday date."""
        shifts: list[ResolvedJumuahShift] = []
        for idx, slot in enumerate(self.resolve_jumuah_slots(), start=1):
            k_dt = local_hhmm_to_utc(friday_date, slot.khutbah_time, tz_id)
            i_dt = local_hhmm_to_utc(friday_date, slot.iqamah_time, tz_id)
            if k_dt is None or i_dt is None:
                continue
            shifts.append(
                ResolvedJumuahShift(
                    shift_number=idx,
                    label=slot.label,
                    khutbah=k_dt,
                    iqamah=i_dt,
                    languages=slot.languages,
                    imam_or_note=slot.imam_or_note,
                )
            )
        return shifts

    def _compute_jumuah_for_week(
        self, reference_date: dt_date, tz_id: str
    ) -> tuple[ResolvedJumuahShift, ...]:
        days_until_friday = (4 - reference_date.weekday()) % 7
        friday_date = reference_date + timedelta(days=days_until_friday)
        return tuple(self.compute_jumuah_shifts_for_date(friday_date, tz_id))

    def _resolve_today_or_fallback(self, today_date: dt_date) -> DailyPrayerTimes:
        today = self.get_day_from_cache(today_date)
        if today is not None:
            return today
        data = self.coordinator.data
        if data is None or not data.months_cache:
            raise RuntimeError("Waqti coordinator has no cached prayer data")
        first_month = next(iter(data.months_cache.values()))
        return next(iter(first_month.values()))

    def _resolve_ramadan_night_times(
        self,
        now_utc: datetime,
        yesterday: DailyPrayerTimes | None,
        today: DailyPrayerTimes,
        tz_id: str,
    ) -> tuple[datetime | None, datetime | None]:
        taraweeh_hhmm, qiyam_hhmm, is_manual_sp = self.resolve_taraweeh_and_qiyam_hhmm()
        is_ramadan_night = today.hijri_date.is_ramadan or today.hijri_date_after_maghrib.is_ramadan
        taraweeh_time: datetime | None = None
        if taraweeh_hhmm and (is_ramadan_night or is_manual_sp):
            taraweeh_time = resolve_taraweeh_datetime(today, taraweeh_hhmm)
        if (
            taraweeh_hhmm
            and yesterday is not None
            and (not today.fajr.is_valid or now_utc < today.fajr.instant)
        ):
            y_ramadan = (
                yesterday.hijri_date.is_ramadan or yesterday.hijri_date_after_maghrib.is_ramadan
            )
            if y_ramadan or is_manual_sp:
                y_taraweeh = resolve_taraweeh_datetime(yesterday, taraweeh_hhmm)
                if y_taraweeh is not None and y_taraweeh + timedelta(minutes=60) > now_utc:
                    taraweeh_time = y_taraweeh
        qiyam_time = (
            local_hhmm_to_utc(today.date, qiyam_hhmm, tz_id)
            if qiyam_hhmm and (today.hijri_date.is_ramadan or is_manual_sp)
            else None
        )
        return taraweeh_time, qiyam_time

    def _is_congregation_window_active(
        self,
        now_utc: datetime,
        today_date: dt_date,
        day_windows: tuple[tuple[DailyPrayerTimes | None, dict[str, datetime | None]], ...],
        jumuah_shifts: tuple[ResolvedJumuahShift, ...],
    ) -> bool:
        pre_adhan_min, _, _, silence_min = self.resolve_lead_minutes()
        if any(
            _day_has_active_congregation(now_utc, day_ref, iq_ref, pre_adhan_min, silence_min)
            for day_ref, iq_ref in day_windows
        ):
            return True
        if today_date.weekday() != 4:
            return False
        return any(
            (shift.khutbah - timedelta(minutes=pre_adhan_min))
            <= now_utc
            < (shift.iqamah + timedelta(minutes=silence_min))
            for shift in jumuah_shifts
        )

    def compute_state(self, now_utc: datetime) -> WaqtiComputedState:
        """Compute full Waqti sensor and binary sensor state at now_utc."""
        tz_id = self.coordinator.timezone_id
        tz = resolve_zoneinfo(tz_id, self.hass.config.time_zone)
        today_date = now_utc.astimezone(tz).date()

        today = self._resolve_today_or_fallback(today_date)
        yesterday = self.get_day_from_cache(today_date - timedelta(days=1))
        tomorrow = self.get_day_from_cache(today_date + timedelta(days=1))
        day_after = self.get_day_from_cache(today_date + timedelta(days=2))

        iqamah_times = self.compute_iqamah_map(today)
        tomorrow_iqamah = self.compute_iqamah_map(tomorrow) if tomorrow else {}
        yesterday_iqamah = self.compute_iqamah_map(yesterday) if yesterday else {}
        day_after_iqamah = self.compute_iqamah_map(day_after) if day_after else {}

        jumuah_shifts = self._compute_jumuah_for_week(today_date, tz_id)
        jumuah_khutbah = jumuah_shifts[0].khutbah if jumuah_shifts else None
        jumuah_iqamah = jumuah_shifts[0].iqamah if jumuah_shifts else None
        imsak_offset_min, _ = self.resolve_timing_extras()

        current_prayer = _resolve_current_prayer(now_utc, yesterday, today, tomorrow)
        next_prayer, next_prayer_time = _resolve_next_prayer(
            now_utc, today_date, yesterday, today, tomorrow, day_after, jumuah_khutbah
        )
        next_iqamah_time = _resolve_next_iqamah(
            now_utc,
            today_date,
            (yesterday_iqamah, iqamah_times, tomorrow_iqamah),
            day_after_iqamah,
            jumuah_shifts,
        )
        active_hijri = (
            today.hijri_date_after_maghrib if now_utc >= today.maghrib.instant else today.hijri_date
        )
        prohibited, prohibited_reason = _resolve_prohibited_window(now_utc, today)
        taraweeh_time, qiyam_time = self._resolve_ramadan_night_times(
            now_utc, yesterday, today, tz_id
        )
        eid_resolved = self._resolve_all_eid_prayers(today_date, tz_id)
        next_eid = next(
            (item for item in eid_resolved if item.salah + timedelta(hours=2) >= now_utc),
            None,
        )

        data = self.coordinator.data
        mosque_profile = data.mosque_profile if data else None
        active_announcements, urgent_active = _resolve_active_announcements(
            mosque_profile, today_date
        )
        congregation_window = self._is_congregation_window_active(
            now_utc,
            today_date,
            ((yesterday, yesterday_iqamah), (today, iqamah_times), (tomorrow, tomorrow_iqamah)),
            jumuah_shifts,
        )
        lat, lon = self.coordinator.coordinates
        return WaqtiComputedState(
            now_utc=now_utc,
            today=today,
            tomorrow=tomorrow,
            mosque_profile=mosque_profile,
            iqamah_times=iqamah_times,
            tomorrow_iqamah_times=tomorrow_iqamah,
            jumuah_khutbah=jumuah_khutbah,
            jumuah_iqamah=jumuah_iqamah,
            jumuah_shifts=jumuah_shifts,
            imsak_time=today.fajr.instant - timedelta(minutes=imsak_offset_min),
            imsak_offset_minutes=imsak_offset_min,
            taraweeh_time=taraweeh_time,
            qiyam_time=qiyam_time,
            next_eid_prayer=next_eid,
            eid_prayers_resolved=eid_resolved,
            active_announcements=active_announcements,
            urgent_announcement_active=urgent_active,
            khutbah_details=mosque_profile.khutbah if mosque_profile else None,
            current_prayer=current_prayer,
            next_prayer=next_prayer,
            next_prayer_time=next_prayer_time,
            next_iqamah_time=next_iqamah_time,
            active_hijri_date=active_hijri,
            prohibited_prayer_time=prohibited,
            prohibited_reason=prohibited_reason,
            fasting_active=_is_fasting_active(now_utc, (yesterday, today, tomorrow)),
            ramadan_active=active_hijri.is_ramadan,
            congregation_window=congregation_window,
            qibla_bearing=calculate_qibla_bearing(lat, lon),
            qibla_distance_km=calculate_qibla_distance_km(lat, lon),
            day_after_tomorrow=day_after,
            day_after_tomorrow_iqamah_times=day_after_iqamah,
        )

    def _build_daily_slot_events(
        self,
        day: DailyPrayerTimes,
        slot: str,
        iq_dt: datetime | None,
        fmt_local: Callable[[datetime], str],
    ) -> list[WaqtiScheduledEvent]:
        ev = day.get_slot(slot)
        if ev is None or not ev.is_valid:
            return []
        pre_adhan_min, pre_iqamah_min, _, _ = self.resolve_lead_minutes()
        _, countdown_sec = self.resolve_timing_extras()
        items: list[WaqtiScheduledEvent] = []
        if pre_adhan_min > 0:
            pre_dt = ev.instant - timedelta(minutes=pre_adhan_min)
            items.append(WaqtiScheduledEvent(pre_dt, EVENT_TYPE_PRE_ADHAN, slot, fmt_local(pre_dt)))
        items.append(WaqtiScheduledEvent(ev.instant, EVENT_TYPE_ADHAN, slot, ev.local))
        if iq_dt is not None:
            if pre_iqamah_min > 0:
                pre_iq_dt = iq_dt - timedelta(minutes=pre_iqamah_min)
                items.append(
                    WaqtiScheduledEvent(
                        pre_iq_dt, EVENT_TYPE_PRE_IQAMAH, slot, fmt_local(pre_iq_dt)
                    )
                )
            if countdown_sec > 0:
                cd_dt = iq_dt - timedelta(seconds=countdown_sec)
                items.append(
                    WaqtiScheduledEvent(
                        cd_dt,
                        EVENT_TYPE_PRE_IQAMAH_COUNTDOWN,
                        slot,
                        fmt_local(cd_dt),
                        extra={"countdown_seconds": countdown_sec},
                    )
                )
            items.append(WaqtiScheduledEvent(iq_dt, EVENT_TYPE_IQAMAH, slot, fmt_local(iq_dt)))
        return items

    def _build_jumuah_shift_events(
        self,
        shift: ResolvedJumuahShift,
        total_shifts: int,
        fmt_local: Callable[[datetime], str],
    ) -> list[WaqtiScheduledEvent]:
        pre_adhan_min, pre_iqamah_min, _, _ = self.resolve_lead_minutes()
        _, countdown_sec = self.resolve_timing_extras()
        extra = {"shift": shift.shift_number, "total_shifts": total_shifts, "label": shift.label}
        items: list[WaqtiScheduledEvent] = []
        if pre_adhan_min > 0:
            pre_k = shift.khutbah - timedelta(minutes=pre_adhan_min)
            items.append(
                WaqtiScheduledEvent(
                    pre_k, EVENT_TYPE_PRE_ADHAN, "jumuah", fmt_local(pre_k), extra=extra
                )
            )
        items.append(
            WaqtiScheduledEvent(
                shift.khutbah,
                EVENT_TYPE_JUMUAH_KHUTBAH,
                "jumuah",
                fmt_local(shift.khutbah),
                extra=extra,
            )
        )
        if pre_iqamah_min > 0:
            pre_iq = shift.iqamah - timedelta(minutes=pre_iqamah_min)
            items.append(
                WaqtiScheduledEvent(
                    pre_iq, EVENT_TYPE_PRE_IQAMAH, "jumuah", fmt_local(pre_iq), extra=extra
                )
            )
        if countdown_sec > 0:
            cd_iq = shift.iqamah - timedelta(seconds=countdown_sec)
            items.append(
                WaqtiScheduledEvent(
                    cd_iq,
                    EVENT_TYPE_PRE_IQAMAH_COUNTDOWN,
                    "jumuah",
                    fmt_local(cd_iq),
                    extra={**extra, "countdown_seconds": countdown_sec},
                )
            )
        items.append(
            WaqtiScheduledEvent(
                shift.iqamah,
                EVENT_TYPE_JUMUAH_IQAMAH,
                "jumuah",
                fmt_local(shift.iqamah),
                extra=extra,
            )
        )
        return items

    def _collect_fasting_and_night_events(
        self, day: DailyPrayerTimes, fmt_local: Callable[[datetime], str]
    ) -> list[WaqtiScheduledEvent]:
        _, _, suhur_warning_min, _ = self.resolve_lead_minutes()
        imsak_offset_min, _ = self.resolve_timing_extras()
        items: list[WaqtiScheduledEvent] = []
        if imsak_offset_min > 0:
            imsak_dt = day.fajr.instant - timedelta(minutes=imsak_offset_min)
            items.append(
                WaqtiScheduledEvent(
                    imsak_dt,
                    EVENT_TYPE_IMSAK,
                    "fajr",
                    fmt_local(imsak_dt),
                    extra={"offset_minutes": imsak_offset_min},
                )
            )
        if suhur_warning_min > 0:
            suhur_dt = day.fajr.instant - timedelta(minutes=suhur_warning_min)
            items.append(
                WaqtiScheduledEvent(suhur_dt, EVENT_TYPE_SUHUR_WARNING, "fajr", fmt_local(suhur_dt))
            )
        items.append(
            WaqtiScheduledEvent(day.maghrib.instant, EVENT_TYPE_IFTAR, "maghrib", day.maghrib.local)
        )
        items.append(
            WaqtiScheduledEvent(
                day.third_night.instant,
                EVENT_TYPE_THIRD_NIGHT_START,
                "third_night",
                day.third_night.local,
            )
        )
        return items

    def _collect_special_prayer_events(
        self, day: DailyPrayerTimes, fmt_local: Callable[[datetime], str]
    ) -> list[WaqtiScheduledEvent]:
        items: list[WaqtiScheduledEvent] = []
        t_hhmm, q_hhmm, is_manual_sp = self.resolve_taraweeh_and_qiyam_hhmm()
        is_ramadan_night = day.hijri_date.is_ramadan or day.hijri_date_after_maghrib.is_ramadan
        if t_hhmm and (is_ramadan_night or is_manual_sp):
            t_dt = resolve_taraweeh_datetime(day, t_hhmm)
            if t_dt is not None:
                items.append(
                    WaqtiScheduledEvent(t_dt, EVENT_TYPE_TARAWEEH, "taraweeh", fmt_local(t_dt))
                )
        if q_hhmm and (day.hijri_date.is_ramadan or is_manual_sp):
            q_dt = local_hhmm_to_utc(day.date, q_hhmm, day.timezone)
            if q_dt is not None:
                items.append(WaqtiScheduledEvent(q_dt, EVENT_TYPE_QIYAM, "qiyam", fmt_local(q_dt)))
        for eid_item in self.resolve_eid_prayers_for_date(day.date, day.timezone, day.hijri_date):
            eid_extra = {"eid_type": eid_item.eid_type, "label": eid_item.label}
            if eid_item.takbirat is not None:
                items.append(
                    WaqtiScheduledEvent(
                        eid_item.takbirat,
                        EVENT_TYPE_EID_TAKBIRAT,
                        "eid",
                        fmt_local(eid_item.takbirat),
                        extra=eid_extra,
                    )
                )
            items.append(
                WaqtiScheduledEvent(
                    eid_item.salah,
                    EVENT_TYPE_EID_SALAH,
                    "eid",
                    fmt_local(eid_item.salah),
                    extra=eid_extra,
                )
            )
        return items

    def _collect_events_for_day(self, day: DailyPrayerTimes) -> list[WaqtiScheduledEvent]:
        """Collect all scheduled automation events belonging to day's prayer table."""
        iqamah_map = self.compute_iqamah_map(day)
        tz = resolve_zoneinfo(day.timezone, self.hass.config.time_zone)

        def _fmt_local(dt_utc: datetime) -> str:
            return dt_utc.astimezone(tz).strftime("%Y-%m-%dT%H:%M")

        events: list[WaqtiScheduledEvent] = []
        for slot in ADHAN_PRAYERS:
            events.extend(
                self._build_daily_slot_events(day, slot, iqamah_map.get(slot), _fmt_local)
            )
        events.extend(self._collect_fasting_and_night_events(day, _fmt_local))

        if day.date.weekday() == 4:
            friday_shifts = self.compute_jumuah_shifts_for_date(day.date, day.timezone)
            total_shifts = len(friday_shifts)
            for j_shift in friday_shifts:
                events.extend(self._build_jumuah_shift_events(j_shift, total_shifts, _fmt_local))

        events.extend(self._collect_special_prayer_events(day, _fmt_local))

        day_iso = day.date.isoformat()
        day_weekday = day.date.weekday()
        for sched_ev in events:
            sched_ev.prayer_date = day_iso
            sched_ev.prayer_weekday = day_weekday
        return events

    def _collect_boundary_instants(self, day: DailyPrayerTimes) -> list[datetime]:
        pre_adhan_min, _, _, silence_min = self.resolve_lead_minutes()
        imsak_offset_min, _ = self.resolve_timing_extras()
        iqamah_map = self.compute_iqamah_map(day)
        tz = resolve_zoneinfo(day.timezone, self.hass.config.time_zone)
        tomorrow_rollover = datetime.combine(
            day.date + timedelta(days=1),
            datetime.min.time(),
            tzinfo=tz,
        ).astimezone(UTC) + timedelta(seconds=1)

        instants: list[datetime] = [
            tomorrow_rollover,
            day.fajr.instant,
            day.fajr_certain.instant,
            day.shuruk.instant,
            day.duha.instant,
            day.istiwa.instant,
            day.dhuhr.instant,
            day.asr.instant,
            day.asr_end.instant,
            day.maghrib.instant,
            day.ishaa.instant,
            day.half_night.instant,
            day.third_night.instant,
        ]
        if imsak_offset_min > 0:
            instants.append(day.fajr.instant - timedelta(minutes=imsak_offset_min))
        for slot in ADHAN_PRAYERS:
            ev = day.get_slot(slot)
            if ev is None:
                continue
            iq_dt = iqamah_map.get(slot)
            instants.append(ev.instant - timedelta(minutes=pre_adhan_min))
            instants.append((iq_dt or ev.instant) + timedelta(minutes=silence_min))
            if iq_dt is not None:
                instants.append(iq_dt)
        if day.date.weekday() == 4:
            for j_shift in self.compute_jumuah_shifts_for_date(day.date, day.timezone):
                instants.extend(
                    (
                        j_shift.khutbah - timedelta(minutes=pre_adhan_min),
                        j_shift.khutbah,
                        j_shift.iqamah,
                        j_shift.iqamah + timedelta(minutes=silence_min),
                    )
                )
        return instants

    def _get_candidate_events_and_boundaries(
        self, reference_utc: datetime
    ) -> tuple[list[WaqtiScheduledEvent], list[datetime]]:
        local_date = reference_utc.astimezone(
            resolve_zoneinfo(self.coordinator.timezone_id, self.hass.config.time_zone)
        ).date()
        events: list[WaqtiScheduledEvent] = []
        boundaries: list[datetime] = []

        for delta in (-1, 0, 1):
            day = self.get_day_from_cache(local_date + timedelta(days=delta))
            if day is None:
                continue
            day_events = self._collect_events_for_day(day)
            events.extend(day_events)
            boundaries.extend(self._collect_boundary_instants(day))
            boundaries.extend(ev.instant for ev in day_events)
        return events, boundaries

    @callback
    def _schedule_next(self, now_utc: datetime) -> None:
        if self._timer_unsub is not None:
            self._timer_unsub()
            self._timer_unsub = None

        _, boundaries = self._get_candidate_events_and_boundaries(now_utc)
        future = [dt for dt in boundaries if dt > now_utc]
        if not future:
            return
        self._timer_unsub = async_track_point_in_utc_time(
            self.hass,
            self._handle_timer_fired,
            min(future),
        )

    @callback
    def _dispatch_event(self, scheduled: WaqtiScheduledEvent) -> None:
        device_reg = dr.async_get(self.hass)
        device = device_reg.async_get_device(identifiers={(DOMAIN, self.entry.entry_id)})
        attrs: dict[str, Any] = {
            "prayer": scheduled.prayer,
            "local_time": scheduled.local_time,
            "scheduled_utc": scheduled.instant.isoformat(),
            "entry_id": self.entry.entry_id,
            "mode": self.coordinator.mode,
        }
        if scheduled.prayer_date is not None:
            attrs["prayer_date"] = scheduled.prayer_date
        if scheduled.prayer_weekday is not None:
            attrs["prayer_weekday"] = scheduled.prayer_weekday
        if scheduled.extra:
            attrs.update(scheduled.extra)
        if device is not None:
            attrs["device_id"] = device.id

        for listener in list(self._event_listeners):
            listener(scheduled.event_type, dict(attrs))

        self.hass.bus.async_fire(EVENT_WAQTI, {"type": scheduled.event_type, **attrs})

    @callback
    def _emit_event(self, scheduled: WaqtiScheduledEvent) -> None:
        shift_suffix = (
            f":{scheduled.extra['shift']}" if scheduled.extra and "shift" in scheduled.extra else ""
        )
        key = (
            scheduled.event_type,
            f"{scheduled.prayer}{shift_suffix}",
            int(scheduled.instant.timestamp()),
        )
        if key in self._fired_keys:
            return
        if len(self._fired_keys) > 256:
            self._fired_keys.clear()
        self._fired_keys.add(key)
        self._dispatch_event(scheduled)

    @callback
    def _process_due_events(self, now_utc: datetime) -> None:
        """Emit or suppress boundary events due between last processed instant and now_utc."""
        window_start = self._last_processed_utc
        window_end = now_utc + timedelta(seconds=1)

        events, _ = self._get_candidate_events_and_boundaries(now_utc)
        due_events = sorted(
            (ev for ev in events if window_start < ev.instant <= window_end),
            key=lambda item: item.instant,
        )
        staleness_cutoff = now_utc - timedelta(seconds=MAX_EVENT_STALENESS_SECONDS)
        for ev in due_events:
            if ev.instant < staleness_cutoff:
                _LOGGER.warning(
                    "Suppressed stale Waqti event '%s' (%s) delayed by %ds",
                    ev.event_type,
                    ev.prayer,
                    int((now_utc - ev.instant).total_seconds()),
                )
                continue
            self._emit_event(ev)

        self._last_processed_utc = now_utc

    @callback
    def _handle_timer_fired(self, fired_at: datetime) -> None:
        now_utc = max(fired_at, dt_util.utcnow())
        self._process_due_events(now_utc)
        self._last_state = self.compute_state(now_utc)
        for listener in list(self._entity_listeners):
            listener()

        # Refresh coordinator automatically if midnight crossed into an uncached month
        if self._last_state.tomorrow is None:
            self.hass.async_create_task(self.coordinator.async_request_refresh())

        self._schedule_next(now_utc)
