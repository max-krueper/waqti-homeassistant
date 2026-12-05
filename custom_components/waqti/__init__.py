"""The Waqti integration."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import WaqtiApiClient
from .const import (
    ATTR_ENTRY_ID,
    DOMAIN,
    ISSUE_MOSQUE_NOT_FOUND,
    ISSUE_POLAR_INVALID_TIMES,
    REFRESH_COOLDOWN_SECONDS,
    SERVICE_REFRESH_SCHEDULE,
    build_user_agent,
)
from .coordinator import WaqtiDataUpdateCoordinator, WaqtiScheduleEngine

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.CALENDAR,
    Platform.IMAGE,
]

_REFRESH_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): cv.string})


@dataclass(slots=True)
class WaqtiRuntimeData:
    """Runtime objects stored on ConfigEntry.runtime_data."""

    client: WaqtiApiClient
    coordinator: WaqtiDataUpdateCoordinator
    schedule_engine: WaqtiScheduleEngine


type WaqtiConfigEntry = ConfigEntry[WaqtiRuntimeData]


def _resolve_refresh_targets(hass: HomeAssistant, entry_id: str | None) -> list[WaqtiConfigEntry]:
    """Resolve loaded Waqti config entries targeted by waqti.refresh_schedule."""
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_loaded",
                translation_placeholders={"entry_id": entry_id},
            )
        return [entry]

    targets: list[WaqtiConfigEntry] = list(hass.config_entries.async_loaded_entries(DOMAIN))
    if not targets:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="no_loaded_entries",
        )
    return targets


def _enforce_refresh_cooldown(targets: list[WaqtiConfigEntry], now_mono: float) -> None:
    """Reject manual refresh requests triggered faster than REFRESH_COOLDOWN_SECONDS."""
    for target_entry in targets:
        last = target_entry.runtime_data.coordinator.last_manual_refresh_monotonic
        if last is not None and (now_mono - last) < REFRESH_COOLDOWN_SECONDS:
            remaining = max(1, math.ceil(REFRESH_COOLDOWN_SECONDS - (now_mono - last)))
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="refresh_cooldown",
                translation_placeholders={"seconds": str(remaining)},
            )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up domain-level Waqti service actions."""

    async def _async_handle_refresh_schedule(call: ServiceCall) -> None:
        targets = _resolve_refresh_targets(hass, call.data.get(ATTR_ENTRY_ID))
        now_mono = time.monotonic()
        _enforce_refresh_cooldown(targets, now_mono)

        for target_entry in targets:
            coordinator = target_entry.runtime_data.coordinator
            coordinator.last_manual_refresh_monotonic = now_mono
            await coordinator.async_refresh()
            if not coordinator.last_update_success:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="refresh_failed",
                    translation_placeholders={"title": target_entry.title},
                )

    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH_SCHEDULE):
        hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH_SCHEDULE,
            _async_handle_refresh_schedule,
            schema=_REFRESH_SCHEMA,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: WaqtiConfigEntry) -> bool:
    """Set up Waqti from a config entry."""
    client = WaqtiApiClient(
        session=async_get_clientsession(hass),
        user_agent=build_user_agent(),
    )

    coordinator = WaqtiDataUpdateCoordinator(hass=hass, entry=entry, client=client)
    await coordinator.async_load_cache()
    await coordinator.async_config_entry_first_refresh()

    schedule_engine = WaqtiScheduleEngine(
        hass=hass,
        entry=entry,
        coordinator=coordinator,
    )
    schedule_engine.async_start()

    entry.runtime_data = WaqtiRuntimeData(
        client=client,
        coordinator=coordinator,
        schedule_engine=schedule_engine,
    )

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: WaqtiConfigEntry) -> None:
    """Reload integration when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: WaqtiConfigEntry) -> bool:
    """Unload a Waqti config entry and clear entry-scoped Repair issues."""
    entry.runtime_data.schedule_engine.async_shutdown()
    ir.async_delete_issue(hass, DOMAIN, ISSUE_MOSQUE_NOT_FOUND.format(entry_id=entry.entry_id))
    ir.async_delete_issue(hass, DOMAIN, ISSUE_POLAR_INVALID_TIMES.format(entry_id=entry.entry_id))
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
