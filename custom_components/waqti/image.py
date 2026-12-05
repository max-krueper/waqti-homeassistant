"""Image platform exposing the synced Waqti mosque logo for dashboards and wall kiosks."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import WaqtiConfigEntry
from .api import decode_logo_data_uri
from .const import MODE_MOSQUE_SYNC
from .coordinator import WaqtiDataUpdateCoordinator, WaqtiScheduleEngine
from .entity import WaqtiEntity, async_cleanup_stale_entities

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaqtiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Waqti mosque logo image entity when Mosque Sync publishes a valid raster logo."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    mosque = coordinator.data.mosque_profile if coordinator.data else None
    has_valid_logo = (
        coordinator.mode == MODE_MOSQUE_SYNC
        and mosque is not None
        and decode_logo_data_uri(mosque.logo_data_uri) is not None
    )
    active_unique_ids = {f"{entry.entry_id}_mosque_logo"} if has_valid_logo else set()
    await async_cleanup_stale_entities(hass, entry, Platform.IMAGE, active_unique_ids)
    if not has_valid_logo:
        return

    async_add_entities(
        [
            WaqtiMosqueLogoImageEntity(
                hass=hass,
                entry=entry,
                coordinator=coordinator,
                schedule_engine=runtime.schedule_engine,
            )
        ]
    )


class WaqtiMosqueLogoImageEntity(WaqtiEntity, ImageEntity):
    """Synced raster logo of the selected Waqti mosque."""

    _attr_translation_key = "mosque_logo"
    _attr_should_poll = False

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WaqtiConfigEntry,
        coordinator: WaqtiDataUpdateCoordinator,
        schedule_engine: WaqtiScheduleEngine,
    ) -> None:
        WaqtiEntity.__init__(self, entry, coordinator, schedule_engine, "mosque_logo")
        ImageEntity.__init__(self, hass)
        self._logo_bytes: bytes | None = None
        self._last_updated_epoch: int | None = None
        self._sync_logo_from_profile(initial=True)

    def _sync_logo_from_profile(self, *, initial: bool = False) -> None:
        mosque = self.coordinator.data.mosque_profile if self.coordinator.data else None
        if mosque is None:
            return
        if not initial and self._last_updated_epoch == mosque.updated_at_epoch_seconds:
            return

        self._last_updated_epoch = mosque.updated_at_epoch_seconds
        decoded = decode_logo_data_uri(mosque.logo_data_uri)
        if decoded is None:
            self._logo_bytes = None
            self._attr_image_last_updated = None
        else:
            content_type, image_bytes = decoded
            self._attr_content_type = content_type
            self._logo_bytes = image_bytes
            self._attr_image_last_updated = dt_util.utcnow()

        # Invalidate ImageEntity @cached_property attributes so updates reflect immediately
        self.__dict__.pop("content_type", None)
        self.__dict__.pop("image_last_updated", None)
        if not initial:
            self.async_update_token()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sync_logo_from_profile(initial=False)
        super()._handle_coordinator_update()

    async def async_image(self) -> bytes | None:
        """Return decoded PNG or JPEG mosque logo bytes."""
        return self._logo_bytes
