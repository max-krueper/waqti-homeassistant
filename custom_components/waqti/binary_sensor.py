"""Binary sensor platform for the Waqti integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WaqtiConfigEntry
from .const import MODE_MOSQUE_SYNC
from .coordinator import (
    WaqtiComputedState,
    WaqtiDataUpdateCoordinator,
    WaqtiScheduleEngine,
)
from .entity import WaqtiEntity, async_cleanup_stale_entities

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class WaqtiBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describe a Waqti binary sensor entity."""

    is_on_fn: Callable[[WaqtiComputedState], bool]
    attrs_fn: Callable[[WaqtiComputedState], dict[str, Any]] | None = None


BINARY_SENSORS: tuple[WaqtiBinarySensorEntityDescription, ...] = (
    WaqtiBinarySensorEntityDescription(
        key="prohibited_prayer_time",
        translation_key="prohibited_prayer_time",
        is_on_fn=lambda s: s.prohibited_prayer_time,
        attrs_fn=lambda s: {"reason": s.prohibited_reason},
    ),
    WaqtiBinarySensorEntityDescription(
        key="fasting_active",
        translation_key="fasting_active",
        is_on_fn=lambda s: s.fasting_active,
        attrs_fn=lambda s: {
            "fasting_duration_minutes": round(s.today.fasting_seconds / 60.0),
            "is_ramadan": s.ramadan_active,
        },
    ),
    WaqtiBinarySensorEntityDescription(
        key="ramadan_active",
        translation_key="ramadan_active",
        is_on_fn=lambda s: s.ramadan_active,
        attrs_fn=lambda s: {
            "hijri_year": s.active_hijri_date.year,
            "hijri_day": s.active_hijri_date.day,
        },
    ),
    WaqtiBinarySensorEntityDescription(
        key="congregation_window",
        translation_key="congregation_window",
        is_on_fn=lambda s: s.congregation_window,
    ),
    WaqtiBinarySensorEntityDescription(
        key="combine_ishaa",
        translation_key="combine_ishaa",
        is_on_fn=lambda s: s.today.combine_ishaa,
        attrs_fn=lambda s: {
            "ishaa_alternative": s.today.ishaa.alternative,
            "ishaa_transition": s.today.ishaa.transition,
            "fajr_alternative": s.today.fajr.alternative,
            "fajr_transition": s.today.fajr.transition,
            "night_length_hours": round(s.today.night_length_seconds / 3600.0, 2),
        },
    ),
)

MOSQUE_SYNC_BINARY_SENSORS: tuple[WaqtiBinarySensorEntityDescription, ...] = (
    WaqtiBinarySensorEntityDescription(
        key="urgent_announcement",
        translation_key="urgent_announcement",
        is_on_fn=lambda s: s.urgent_announcement_active,
        attrs_fn=lambda s: next(
            (
                {"title": ann.title, "body": ann.body, "category": ann.category}
                for ann in s.active_announcements
                if ann.urgent
            ),
            {},
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaqtiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Waqti binary sensor entities from a config entry."""
    runtime = entry.runtime_data
    descriptions: list[WaqtiBinarySensorEntityDescription] = list(BINARY_SENSORS)
    if runtime.coordinator.mode == MODE_MOSQUE_SYNC:
        descriptions.extend(MOSQUE_SYNC_BINARY_SENSORS)
    active_unique_ids = {f"{entry.entry_id}_{desc.key}" for desc in descriptions}
    await async_cleanup_stale_entities(hass, entry, Platform.BINARY_SENSOR, active_unique_ids)
    async_add_entities(
        WaqtiBinarySensorEntity(
            entry=entry,
            coordinator=runtime.coordinator,
            schedule_engine=runtime.schedule_engine,
            description=desc,
        )
        for desc in descriptions
    )


class WaqtiBinarySensorEntity(WaqtiEntity, BinarySensorEntity):
    """Binary sensor backed by WaqtiScheduleEngine."""

    entity_description: WaqtiBinarySensorEntityDescription

    def __init__(
        self,
        entry: WaqtiConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
        schedule_engine: WaqtiScheduleEngine,
        description: WaqtiBinarySensorEntityDescription,
    ) -> None:
        super().__init__(entry, coordinator, schedule_engine, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return True when the prayer/fasting/congregation condition is active."""
        state = self.computed
        if state is None:
            return None
        return self.entity_description.is_on_fn(state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra contextual attributes."""
        state = self.computed
        if state is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(state)
