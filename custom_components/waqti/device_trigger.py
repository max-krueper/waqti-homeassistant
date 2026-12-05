"""Device automation triggers for the Waqti integration."""

from __future__ import annotations

from typing import Final, cast

import voluptuous as vol
from homeassistant.components.device_automation import DEVICE_TRIGGER_BASE_SCHEMA
from homeassistant.components.device_automation.exceptions import (
    InvalidDeviceAutomationConfig,
)
from homeassistant.components.homeassistant.triggers import event as event_trigger
from homeassistant.const import (
    CONF_DEVICE_ID,
    CONF_DOMAIN,
    CONF_EVENT,
    CONF_EVENT_DATA,
    CONF_PLATFORM,
    CONF_TYPE,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.trigger import TriggerActionType, TriggerInfo
from homeassistant.helpers.typing import ConfigType

from .const import (
    ADHAN_PRAYERS,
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
    EVENT_TYPES,
    EVENT_WAQTI,
    TRIGGER_SUBTYPE_OPTIONS,
)

CONF_SUBTYPE: Final = "subtype"
TRIGGER_TYPES: Final[set[str]] = set(EVENT_TYPES)

TRIGGER_SCHEMA: Final = DEVICE_TRIGGER_BASE_SCHEMA.extend(
    {
        vol.Required(CONF_TYPE): vol.In(TRIGGER_TYPES),
        vol.Required(CONF_SUBTYPE, default="any"): vol.In(TRIGGER_SUBTYPE_OPTIONS),
    }
)


async def async_validate_trigger_config(hass: HomeAssistant, config: ConfigType) -> ConfigType:
    """Validate device trigger config."""
    return cast(ConfigType, TRIGGER_SCHEMA(config))


async def async_get_triggers(hass: HomeAssistant, device_id: str) -> list[dict[str, str]]:
    """Return available device triggers for a Waqti device."""
    device_reg = dr.async_get(hass)
    device = device_reg.async_get(device_id)
    if device is None or not any(ident[0] == DOMAIN for ident in device.identifiers):
        raise InvalidDeviceAutomationConfig(
            translation_domain=DOMAIN,
            translation_key="device_not_found",
            translation_placeholders={"device": device_id},
        )

    triggers: list[dict[str, str]] = []
    for trigger_type in (
        EVENT_TYPE_PRE_ADHAN,
        EVENT_TYPE_ADHAN,
        EVENT_TYPE_PRE_IQAMAH,
        EVENT_TYPE_IQAMAH,
    ):
        triggers.extend(
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: trigger_type,
                CONF_SUBTYPE: subtype,
            }
            for subtype in ("any", *ADHAN_PRAYERS)
        )

    triggers.extend(
        {
            CONF_PLATFORM: "device",
            CONF_DEVICE_ID: device_id,
            CONF_DOMAIN: DOMAIN,
            CONF_TYPE: EVENT_TYPE_PRE_IQAMAH_COUNTDOWN,
            CONF_SUBTYPE: subtype,
        }
        for subtype in ("any", *ADHAN_PRAYERS, "jumuah")
    )

    triggers.extend(
        [
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_IMSAK,
                CONF_SUBTYPE: "fajr",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_JUMUAH_KHUTBAH,
                CONF_SUBTYPE: "jumuah",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_JUMUAH_IQAMAH,
                CONF_SUBTYPE: "jumuah",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_SUHUR_WARNING,
                CONF_SUBTYPE: "fajr",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_IFTAR,
                CONF_SUBTYPE: "maghrib",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_THIRD_NIGHT_START,
                CONF_SUBTYPE: "any",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_TARAWEEH,
                CONF_SUBTYPE: "taraweeh",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_QIYAM,
                CONF_SUBTYPE: "qiyam",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_EID_TAKBIRAT,
                CONF_SUBTYPE: "eid",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_EID_SALAH,
                CONF_SUBTYPE: "eid",
            },
            {
                CONF_PLATFORM: "device",
                CONF_DEVICE_ID: device_id,
                CONF_DOMAIN: DOMAIN,
                CONF_TYPE: EVENT_TYPE_MOSQUE_ANNOUNCEMENT,
                CONF_SUBTYPE: "announcement",
            },
        ]
    )
    return triggers


async def async_attach_trigger(
    hass: HomeAssistant,
    config: ConfigType,
    action: TriggerActionType,
    trigger_info: TriggerInfo,
) -> CALLBACK_TYPE:
    """Attach a device trigger listening to waqti_event bus events."""
    event_data: dict[str, str] = {
        "device_id": config[CONF_DEVICE_ID],
        "type": config[CONF_TYPE],
    }
    subtype = str(config.get(CONF_SUBTYPE, "any"))
    if subtype != "any":
        event_data["prayer"] = subtype

    event_config = event_trigger.TRIGGER_SCHEMA(
        {
            CONF_PLATFORM: CONF_EVENT,
            event_trigger.CONF_EVENT_TYPE: EVENT_WAQTI,
            CONF_EVENT_DATA: event_data,
        }
    )
    return await event_trigger.async_attach_trigger(
        hass, event_config, action, trigger_info, platform_type="device"
    )
