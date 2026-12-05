"""Base entity class for the Waqti integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTRIBUTION,
    CONF_METHOD,
    DEFAULT_METHOD,
    DOMAIN,
    MODE_MOSQUE_SYNC,
    WAQTI_HOME_URL,
    WAQTI_MOSQUE_URL_TEMPLATE,
)
from .coordinator import WaqtiComputedState, WaqtiDataUpdateCoordinator, WaqtiScheduleEngine


class WaqtiEntity(CoordinatorEntity[WaqtiDataUpdateCoordinator]):
    """Shared base entity providing Waqti DeviceInfo, attribution, and boundary updates."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(
        self,
        entry: ConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
        schedule_engine: WaqtiScheduleEngine,
        entity_key: str,
    ) -> None:
        super().__init__(coordinator)
        self.entry = entry
        self.schedule_engine = schedule_engine
        self._attr_unique_id = f"{entry.entry_id}_{entity_key}"

        mosque = coordinator.data.mosque_profile if coordinator.data else None
        if coordinator.mode == MODE_MOSQUE_SYNC and mosque is not None:
            model = f"Mosque Sync ({mosque.base_method})"
            config_url = WAQTI_MOSQUE_URL_TEMPLATE.format(slug=mosque.slug)
        else:
            method = str(
                entry.options.get(CONF_METHOD) or entry.data.get(CONF_METHOD) or DEFAULT_METHOD
            )
            model = f"Calculation ({method})"
            config_url = WAQTI_HOME_URL

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="Waqti",
            model=model,
            name=entry.title,
            configuration_url=config_url,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def computed(self) -> WaqtiComputedState | None:
        """Return latest computed prayer and congregation state."""
        return self.schedule_engine.current_state

    async def async_added_to_hass(self) -> None:
        """Subscribe to schedule engine boundary notifications in addition to coordinator."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.schedule_engine.async_add_entity_listener(self._handle_coordinator_update)
        )


async def async_cleanup_stale_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    platform_domain: str,
    active_unique_ids: set[str],
) -> None:
    """Remove orphaned Waqti entities for this entry/platform that are no longer active."""
    ent_reg = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if reg_entry.domain == platform_domain and reg_entry.unique_id not in active_unique_ids:
            ent_reg.async_remove(reg_entry.entity_id)
