"""Sensor platform for the Waqti integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import DEGREE, EntityCategory, Platform, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import WaqtiConfigEntry
from .const import (
    CONF_IQAMAH_RULES,
    CONF_PROFILE_TYPE,
    CURRENT_PRAYER_OPTIONS,
    IQAMAH_PRAYER_SLOTS,
    MODE_MOSQUE_SYNC,
    NEXT_PRAYER_OPTIONS,
    PROFILE_MOSQUE,
)
from .coordinator import (
    WaqtiComputedState,
    WaqtiDataUpdateCoordinator,
    WaqtiScheduleEngine,
    resolve_zoneinfo,
)
from .entity import WaqtiEntity, async_cleanup_stale_entities

PARALLEL_UPDATES = 0


def _slot_attrs(state: WaqtiComputedState, slot: str) -> dict[str, Any]:
    event = state.today.get_slot(slot)
    if event is None:
        return {}
    attrs: dict[str, Any] = {
        "local_time": event.local,
        "validity": event.validity,
        "security_minutes": event.security,
        "method": state.today.method,
    }
    if event.solar_elevation is not None:
        attrs["solar_elevation"] = round(event.solar_elevation, 3)
    tomorrow_ev = state.tomorrow.get_slot(slot) if state.tomorrow is not None else None
    if tomorrow_ev is not None and tomorrow_ev.is_valid:
        attrs["tomorrow_time"] = tomorrow_ev.instant.isoformat()
    after_ev = (
        state.day_after_tomorrow.get_slot(slot) if state.day_after_tomorrow is not None else None
    )
    candidates = [
        cand.instant
        for cand in (event, tomorrow_ev, after_ev)
        if cand is not None and cand.is_valid
    ]
    next_dt = next((dt for dt in candidates if dt > state.now_utc), None)
    if next_dt is None and tomorrow_ev is not None and tomorrow_ev.is_valid:
        next_dt = tomorrow_ev.instant
    if next_dt is not None:
        attrs["next_occurrence"] = next_dt.isoformat()
    return attrs


@dataclass(frozen=True, kw_only=True)
class WaqtiSensorEntityDescription(SensorEntityDescription):
    """Describe a Waqti sensor entity."""

    value_fn: Callable[[WaqtiComputedState], StateType | datetime]
    attrs_fn: Callable[[WaqtiComputedState], dict[str, Any]] | None = None


def _build_core_descriptions(ihtiyat_default: bool) -> tuple[WaqtiSensorEntityDescription, ...]:
    return (
        WaqtiSensorEntityDescription(
            key="fajr",
            translation_key="fajr",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.fajr.instant,
            attrs_fn=lambda s: _slot_attrs(s, "fajr"),
        ),
        WaqtiSensorEntityDescription(
            key="imsak",
            translation_key="imsak",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.imsak_time,
            attrs_fn=lambda s: {
                "offset_minutes": s.imsak_offset_minutes,
                "local_time": s.imsak_time.astimezone(resolve_zoneinfo(s.today.timezone)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
            },
        ),
        WaqtiSensorEntityDescription(
            key="fajr_certain",
            translation_key="fajr_certain",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_registry_enabled_default=ihtiyat_default,
            value_fn=lambda s: s.today.fajr_certain.instant,
            attrs_fn=lambda s: _slot_attrs(s, "fajr_certain"),
        ),
        WaqtiSensorEntityDescription(
            key="shuruk",
            translation_key="shuruk",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.shuruk.instant,
            attrs_fn=lambda s: _slot_attrs(s, "shuruk"),
        ),
        WaqtiSensorEntityDescription(
            key="duha",
            translation_key="duha",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.duha.instant,
            attrs_fn=lambda s: _slot_attrs(s, "duha"),
        ),
        WaqtiSensorEntityDescription(
            key="istiwa",
            translation_key="istiwa",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.istiwa.instant,
            attrs_fn=lambda s: _slot_attrs(s, "istiwa"),
        ),
        WaqtiSensorEntityDescription(
            key="dhuhr",
            translation_key="dhuhr",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.dhuhr.instant,
            attrs_fn=lambda s: _slot_attrs(s, "dhuhr"),
        ),
        WaqtiSensorEntityDescription(
            key="asr",
            translation_key="asr",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.asr.instant,
            attrs_fn=lambda s: _slot_attrs(s, "asr"),
        ),
        WaqtiSensorEntityDescription(
            key="asr_two_shadow",
            translation_key="asr_two_shadow",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_registry_enabled_default=False,
            value_fn=lambda s: s.today.asr_two_shadow_length.instant,
            attrs_fn=lambda s: _slot_attrs(s, "asr_two_shadow"),
        ),
        WaqtiSensorEntityDescription(
            key="asr_end",
            translation_key="asr_end",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.asr_end.instant,
            attrs_fn=lambda s: _slot_attrs(s, "asr_end"),
        ),
        WaqtiSensorEntityDescription(
            key="maghrib",
            translation_key="maghrib",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.maghrib.instant,
            attrs_fn=lambda s: _slot_attrs(s, "maghrib"),
        ),
        WaqtiSensorEntityDescription(
            key="ishaa",
            translation_key="ishaa",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.ishaa.instant,
            attrs_fn=lambda s: _slot_attrs(s, "ishaa"),
        ),
        WaqtiSensorEntityDescription(
            key="end_ishaa",
            translation_key="end_ishaa",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_registry_enabled_default=False,
            value_fn=lambda s: s.today.end_ishaa.instant,
            attrs_fn=lambda s: _slot_attrs(s, "end_ishaa"),
        ),
        WaqtiSensorEntityDescription(
            key="first_third_night",
            translation_key="first_third_night",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_registry_enabled_default=False,
            value_fn=lambda s: s.today.first_third_night.instant,
            attrs_fn=lambda s: _slot_attrs(s, "first_third_night"),
        ),
        WaqtiSensorEntityDescription(
            key="half_night",
            translation_key="half_night",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.half_night.instant,
            attrs_fn=lambda s: _slot_attrs(s, "half_night"),
        ),
        WaqtiSensorEntityDescription(
            key="third_night",
            translation_key="third_night",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.today.third_night.instant,
            attrs_fn=lambda s: _slot_attrs(s, "third_night"),
        ),
        WaqtiSensorEntityDescription(
            key="first_third_shuruk",
            translation_key="first_third_shuruk",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_registry_enabled_default=False,
            value_fn=lambda s: s.today.first_third_shuruk.instant,
            attrs_fn=lambda s: _slot_attrs(s, "first_third_shuruk"),
        ),
        WaqtiSensorEntityDescription(
            key="fasting_duration",
            translation_key="fasting_duration",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda s: round(s.today.fasting_seconds / 3600.0, 2),
            attrs_fn=lambda s: {
                "duration_minutes": round(s.today.fasting_seconds / 60.0),
            },
        ),
        WaqtiSensorEntityDescription(
            key="night_duration",
            translation_key="night_duration",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.MEASUREMENT,
            entity_registry_enabled_default=False,
            value_fn=lambda s: round(s.today.night_length_seconds / 3600.0, 2),
            attrs_fn=lambda s: {
                "duration_minutes": round(s.today.night_length_seconds / 60.0),
            },
        ),
        WaqtiSensorEntityDescription(
            key="sunshine_duration",
            translation_key="sunshine_duration",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.MEASUREMENT,
            entity_registry_enabled_default=False,
            value_fn=lambda s: round(s.today.sunshine_seconds / 3600.0, 2),
            attrs_fn=lambda s: {
                "duration_minutes": round(s.today.sunshine_seconds / 60.0),
            },
        ),
        WaqtiSensorEntityDescription(
            key="current_prayer",
            translation_key="current_prayer",
            device_class=SensorDeviceClass.ENUM,
            options=CURRENT_PRAYER_OPTIONS,
            value_fn=lambda s: s.current_prayer,
        ),
        WaqtiSensorEntityDescription(
            key="next_prayer",
            translation_key="next_prayer",
            device_class=SensorDeviceClass.ENUM,
            options=NEXT_PRAYER_OPTIONS,
            value_fn=lambda s: s.next_prayer,
        ),
        WaqtiSensorEntityDescription(
            key="next_prayer_time",
            translation_key="next_prayer_time",
            device_class=SensorDeviceClass.TIMESTAMP,
            value_fn=lambda s: s.next_prayer_time,
        ),
        WaqtiSensorEntityDescription(
            key="hijri_date",
            translation_key="hijri_date",
            value_fn=lambda s: s.active_hijri_date.formatted_en,
            attrs_fn=lambda s: {
                "year": s.active_hijri_date.year,
                "month": s.active_hijri_date.month,
                "day": s.active_hijri_date.day,
                "month_name_en": s.active_hijri_date.month_name_en,
                "month_name_ar": s.active_hijri_date.month_name_ar,
                "iso_date": s.active_hijri_date.iso_str,
                "is_ramadan": s.active_hijri_date.is_ramadan,
            },
        ),
        WaqtiSensorEntityDescription(
            key="qibla_bearing",
            translation_key="qibla_bearing",
            native_unit_of_measurement=DEGREE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda s: s.qibla_bearing,
        ),
        WaqtiSensorEntityDescription(
            key="qibla_distance",
            translation_key="qibla_distance",
            native_unit_of_measurement=UnitOfLength.KILOMETERS,
            state_class=SensorStateClass.MEASUREMENT,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda s: s.qibla_distance_km,
        ),
    )


def _make_iqamah_value_fn(
    slot_key: str,
) -> Callable[[WaqtiComputedState], datetime | None]:
    return lambda state: state.iqamah_times.get(slot_key)


def _make_iqamah_attrs_fn(
    slot_key: str,
) -> Callable[[WaqtiComputedState], dict[str, Any]]:
    def _attrs(state: WaqtiComputedState) -> dict[str, Any]:
        attrs: dict[str, Any] = {}
        today_iq = state.iqamah_times.get(slot_key)
        tom_iq = state.tomorrow_iqamah_times.get(slot_key)
        after_iq = state.day_after_tomorrow_iqamah_times.get(slot_key)
        if tom_iq is not None:
            attrs["tomorrow_iqamah"] = tom_iq.isoformat()
        next_dt = next(
            (dt for dt in (today_iq, tom_iq, after_iq) if dt is not None and dt > state.now_utc),
            tom_iq,
        )
        if next_dt is not None:
            attrs["next_occurrence"] = next_dt.isoformat()
        return attrs

    return _attrs


def _make_jumuah_value_fn(
    shift_idx: int, *, iqamah: bool
) -> Callable[[WaqtiComputedState], datetime | None]:
    def _getter(state: WaqtiComputedState) -> datetime | None:
        if shift_idx >= len(state.jumuah_shifts):
            return None
        shift = state.jumuah_shifts[shift_idx]
        return shift.iqamah if iqamah else shift.khutbah

    return _getter


def _make_jumuah_attrs_fn(
    shift_idx: int,
) -> Callable[[WaqtiComputedState], dict[str, Any]]:
    def _attrs(state: WaqtiComputedState) -> dict[str, Any]:
        if shift_idx >= len(state.jumuah_shifts):
            return {}
        shift = state.jumuah_shifts[shift_idx]
        return {
            "shift_number": shift.shift_number,
            "total_shifts": len(state.jumuah_shifts),
            "label": shift.label,
            "languages": list(shift.languages),
            "imam_or_note": shift.imam_or_note,
        }

    return _attrs


def _iqamah_descriptions(
    *, include_iqamah: bool, jumuah_count: int
) -> list[WaqtiSensorEntityDescription]:
    descriptions: list[WaqtiSensorEntityDescription] = []
    if include_iqamah:
        descriptions.extend(
            WaqtiSensorEntityDescription(
                key=f"{slot}_iqamah",
                translation_key=f"{slot}_iqamah",
                device_class=SensorDeviceClass.TIMESTAMP,
                value_fn=_make_iqamah_value_fn(slot),
                attrs_fn=_make_iqamah_attrs_fn(slot),
            )
            for slot in IQAMAH_PRAYER_SLOTS
        )
        descriptions.append(
            WaqtiSensorEntityDescription(
                key="next_iqamah_time",
                translation_key="next_iqamah_time",
                device_class=SensorDeviceClass.TIMESTAMP,
                value_fn=lambda s: s.next_iqamah_time,
            )
        )

    shift_specs = (
        ("jumuah_khutbah", "jumuah_iqamah"),
        ("jumuah_2_khutbah", "jumuah_2_iqamah"),
        ("jumuah_3_khutbah", "jumuah_3_iqamah"),
    )
    for idx in range(min(jumuah_count, len(shift_specs))):
        k_key, i_key = shift_specs[idx]
        descriptions.extend(
            [
                WaqtiSensorEntityDescription(
                    key=k_key,
                    translation_key=k_key,
                    device_class=SensorDeviceClass.TIMESTAMP,
                    value_fn=_make_jumuah_value_fn(idx, iqamah=False),
                    attrs_fn=_make_jumuah_attrs_fn(idx),
                ),
                WaqtiSensorEntityDescription(
                    key=i_key,
                    translation_key=i_key,
                    device_class=SensorDeviceClass.TIMESTAMP,
                    value_fn=_make_jumuah_value_fn(idx, iqamah=True),
                    attrs_fn=_make_jumuah_attrs_fn(idx),
                ),
            ]
        )
    return descriptions


def _special_prayer_descriptions(
    *,
    include_taraweeh: bool,
    include_qiyam: bool,
    include_eid: bool,
) -> list[WaqtiSensorEntityDescription]:
    descriptions: list[WaqtiSensorEntityDescription] = []
    if include_taraweeh:
        descriptions.append(
            WaqtiSensorEntityDescription(
                key="taraweeh",
                translation_key="taraweeh",
                device_class=SensorDeviceClass.TIMESTAMP,
                value_fn=lambda s: s.taraweeh_time,
                attrs_fn=lambda s: {
                    "configured_time": (
                        s.mosque_profile.taraweeh_time if s.mosque_profile else None
                    ),
                    "is_ramadan": s.ramadan_active,
                },
            )
        )
    if include_qiyam:
        descriptions.append(
            WaqtiSensorEntityDescription(
                key="qiyam",
                translation_key="qiyam",
                device_class=SensorDeviceClass.TIMESTAMP,
                value_fn=lambda s: s.qiyam_time,
                attrs_fn=lambda s: {
                    "configured_time": (s.mosque_profile.qiyam_time if s.mosque_profile else None),
                    "is_ramadan": s.ramadan_active,
                },
            )
        )
    if include_eid:
        descriptions.append(
            WaqtiSensorEntityDescription(
                key="eid_prayer",
                translation_key="eid_prayer",
                device_class=SensorDeviceClass.TIMESTAMP,
                value_fn=lambda s: s.next_eid_prayer.salah if s.next_eid_prayer else None,
                attrs_fn=lambda s: (
                    {
                        "eid_type": s.next_eid_prayer.eid_type,
                        "label": s.next_eid_prayer.label,
                        "takbirat_time": (
                            s.next_eid_prayer.takbirat.isoformat()
                            if s.next_eid_prayer.takbirat
                            else None
                        ),
                        "date_iso": s.next_eid_prayer.date.isoformat(),
                        "languages": list(s.next_eid_prayer.languages),
                        "note": s.next_eid_prayer.note,
                        "upcoming_count": len(s.eid_prayers_resolved),
                    }
                    if s.next_eid_prayer
                    else {"upcoming_count": 0}
                ),
            )
        )
    return descriptions


def _announcement_state(state: WaqtiComputedState) -> str | None:
    if not state.active_announcements:
        return None
    first = state.active_announcements[0]
    text = first.title or first.body
    return text[:250] if text else None


def _announcement_attrs(state: WaqtiComputedState) -> dict[str, Any]:
    items = [
        {
            "id": ann.id,
            "title": ann.title,
            "body": ann.body,
            "urgent": ann.urgent,
            "pinned": ann.pinned,
            "category": ann.category,
            "starts_at": ann.starts_at_iso,
            "expires_at": ann.expires_at_iso,
        }
        for ann in state.active_announcements
    ]
    if not state.active_announcements:
        return {"active_count": 0, "announcements": []}
    top = state.active_announcements[0]
    return {
        "active_count": len(state.active_announcements),
        "urgent": top.urgent,
        "pinned": top.pinned,
        "category": top.category,
        "body": top.body,
        "starts_at": top.starts_at_iso,
        "expires_at": top.expires_at_iso,
        "announcements": items,
    }


def _khutbah_state(state: WaqtiComputedState) -> str | None:
    kh = state.khutbah_details
    if kh is None:
        return None
    text = kh.topic or kh.khatib_name
    return text[:250] if text else None


def _khutbah_attrs(state: WaqtiComputedState) -> dict[str, Any]:
    kh = state.khutbah_details
    if kh is None:
        return {}
    return {
        "khatib_name": kh.khatib_name,
        "topic": kh.topic,
        "date_iso": kh.date_iso,
        "notes": kh.notes,
    }


def _mosque_info_state(state: WaqtiComputedState) -> str | None:
    mp = state.mosque_profile
    if mp is None:
        return None
    return (mp.umbrella_organization or mp.city or "Synced")[:250]


def _mosque_info_attrs(state: WaqtiComputedState) -> dict[str, Any]:
    mp = state.mosque_profile
    if mp is None:
        return {}
    return {
        "arabic_name": mp.arabic_name,
        "official_name": mp.official_name,
        "city": mp.city,
        "country_code": mp.country_code,
        "tv_code": mp.tv_code,
        "is_verified": mp.is_verified,
        "is_claimed": mp.is_claimed,
        "facilities": list(mp.facilities),
        "women_area": mp.women_area,
        "website": mp.website,
        "donation_url": mp.donation_url,
        "zakat_al_fitr_note": mp.zakat_al_fitr_note,
        "fidyah_note": mp.fidyah_note,
        "primary_color_hex": mp.primary_color_hex,
        "accent_color_hex": mp.accent_color_hex,
        "audio_chime_mode": mp.audio_chime_mode,
        "pre_iqamah_countdown_seconds": mp.pre_iqamah_countdown_seconds,
        "silence_duration_minutes": mp.silence_duration_minutes,
    }


def _mosque_sync_descriptions() -> list[WaqtiSensorEntityDescription]:
    return [
        WaqtiSensorEntityDescription(
            key="active_announcement",
            translation_key="active_announcement",
            value_fn=_announcement_state,
            attrs_fn=_announcement_attrs,
        ),
        WaqtiSensorEntityDescription(
            key="khutbah_topic",
            translation_key="khutbah_topic",
            value_fn=_khutbah_state,
            attrs_fn=_khutbah_attrs,
        ),
        WaqtiSensorEntityDescription(
            key="mosque_info",
            translation_key="mosque_info",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=_mosque_info_state,
            attrs_fn=_mosque_info_attrs,
        ),
    ]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaqtiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Waqti sensor entities from a config entry."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    engine = runtime.schedule_engine
    state = engine.current_state

    ihtiyat_default = state is not None and state.today.fajr_mode == "Ihtiyat"

    is_mosque_sync = coordinator.mode == MODE_MOSQUE_SYNC
    is_mosque_profile = entry.data.get(CONF_PROFILE_TYPE) == PROFILE_MOSQUE
    manual_iqamah = entry.options.get(CONF_IQAMAH_RULES) or {}
    has_manual_iqamah = any(
        isinstance(rule, dict) and rule.get("mode") not in (None, "none", "adhan_only")
        for rule in manual_iqamah.values()
    )
    jumuah_count = len(engine.resolve_jumuah_slots())
    taraweeh_hhmm, qiyam_hhmm, _ = engine.resolve_taraweeh_and_qiyam_hhmm()
    has_eid = bool(engine.resolve_eid_slots())

    descriptions: list[WaqtiSensorEntityDescription] = list(
        _build_core_descriptions(ihtiyat_default)
    )
    descriptions.extend(
        _iqamah_descriptions(
            include_iqamah=is_mosque_sync or is_mosque_profile or has_manual_iqamah,
            jumuah_count=jumuah_count,
        )
    )
    descriptions.extend(
        _special_prayer_descriptions(
            include_taraweeh=bool(taraweeh_hhmm),
            include_qiyam=bool(qiyam_hhmm),
            include_eid=has_eid,
        )
    )
    if is_mosque_sync:
        descriptions.extend(_mosque_sync_descriptions())

    active_unique_ids = {f"{entry.entry_id}_{desc.key}" for desc in descriptions}
    await async_cleanup_stale_entities(hass, entry, Platform.SENSOR, active_unique_ids)

    async_add_entities(
        WaqtiSensorEntity(
            entry=entry,
            coordinator=coordinator,
            schedule_engine=engine,
            description=desc,
        )
        for desc in descriptions
    )


class WaqtiSensorEntity(WaqtiEntity, SensorEntity):
    """Sensor entity backed by WaqtiScheduleEngine."""

    entity_description: WaqtiSensorEntityDescription

    def __init__(
        self,
        entry: WaqtiConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
        schedule_engine: WaqtiScheduleEngine,
        description: WaqtiSensorEntityDescription,
    ) -> None:
        super().__init__(entry, coordinator, schedule_engine, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType | datetime:
        """Return sensor value from computed schedule state."""
        state = self.computed
        if state is None:
            return None
        return self.entity_description.value_fn(state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return optional extra state attributes."""
        state = self.computed
        if state is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(state)
