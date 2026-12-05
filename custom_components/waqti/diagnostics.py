"""Diagnostics support for the Waqti integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant

from . import WaqtiConfigEntry

TO_REDACT = {
    CONF_LATITUDE,
    CONF_LONGITUDE,
    "boundNorthWestLat",
    "boundNorthWestLon",
    "boundSouthEastLat",
    "boundSouthEastLon",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: WaqtiConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry with coordinates redacted."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    data = coordinator.data
    state = runtime.schedule_engine.current_state

    mosque_info: dict[str, Any] | None = None
    if data and data.mosque_profile is not None:
        mp = data.mosque_profile
        mosque_info = {
            "slug": mp.slug,
            "tvCode": mp.tv_code,
            "name": mp.name,
            "city": mp.city,
            "countryCode": mp.country_code,
            "elevationMeters": mp.elevation_meters,
            "timezone": mp.timezone,
            "baseMethod": mp.base_method,
            "overrides": mp.overrides,
            "updatedAtEpochSeconds": mp.updated_at_epoch_seconds,
            "latitude": mp.latitude,
            "longitude": mp.longitude,
            "boundNorthWestLat": mp.bound_nw_lat,
            "boundNorthWestLon": mp.bound_nw_lon,
            "boundSouthEastLat": mp.bound_se_lat,
            "boundSouthEastLon": mp.bound_se_lon,
        }

    cached_months = {m: len(days) for m, days in data.months_cache.items()} if data else {}

    today_validity: dict[str, str] | None = None
    if state is not None:
        today_validity = {
            "date": state.today.date.isoformat(),
            "method": state.today.method,
            "asr_method": state.today.asr_method,
            "fajr_mode": state.today.fajr_mode,
            "fajr": state.today.fajr.validity,
            "shuruk": state.today.shuruk.validity,
            "dhuhr": state.today.dhuhr.validity,
            "asr": state.today.asr.validity,
            "maghrib": state.today.maghrib.validity,
            "ishaa": state.today.ishaa.validity,
        }

    return async_redact_data(
        {
            "entry": {
                "entry_id": entry.entry_id,
                "title": entry.title,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "coordinator": {
                "mode": coordinator.mode,
                "config_signature": data.config_signature if data else None,
                "last_sync_utc": (data.last_sync_utc.isoformat() if data else None),
                "cached_months": cached_months,
            },
            "mosque_profile": mosque_info,
            "today_validity": today_validity,
        },
        TO_REDACT,
    )
