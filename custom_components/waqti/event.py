"""Event entity platform for Waqti prayer and congregation automations."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WaqtiConfigEntry
from .const import EVENT_TYPES
from .coordinator import WaqtiDataUpdateCoordinator, WaqtiScheduleEngine
from .entity import WaqtiEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaqtiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Waqti prayer event entity."""
    runtime = entry.runtime_data
    async_add_entities(
        [
            WaqtiPrayerEventEntity(
                entry=entry,
                coordinator=runtime.coordinator,
                schedule_engine=runtime.schedule_engine,
            )
        ]
    )


class WaqtiPrayerEventEntity(WaqtiEntity, EventEntity):
    """Event entity emitting pre-Adhan, Adhan, pre-Iqamah, Iqamah, Suhur, Iftar, and Jumu'ah."""

    _attr_translation_key = "prayer_event"

    def __init__(
        self,
        entry: WaqtiConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
        schedule_engine: WaqtiScheduleEngine,
    ) -> None:
        super().__init__(entry, coordinator, schedule_engine, "prayer_event")
        self._attr_event_types = list(EVENT_TYPES)

    async def async_added_to_hass(self) -> None:
        """Register event listener on schedule engine."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.schedule_engine.async_add_event_listener(self._handle_prayer_event)
        )

    @callback
    def _handle_prayer_event(self, event_type: str, event_attributes: dict[str, Any]) -> None:
        """Emit event and push updated state to Home Assistant."""
        self._trigger_event(event_type, event_attributes)
        self.async_write_ha_state()
