"""Config flow, reconfigure flow, and options flow for the Waqti integration."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    MosqueProfile,
    MosqueSearchHit,
    WaqtiApiClient,
    sanitize_calculation_method,
)
from .const import (
    CONF_ASR_METHOD,
    CONF_ELEVATION,
    CONF_FAJR_MODE,
    CONF_IMSAK_OFFSET_MINUTES,
    CONF_IQAMAH_RULES,
    CONF_JUMUAH,
    CONF_METHOD,
    CONF_MODE,
    CONF_MOSQUE_ID,
    CONF_MOSQUE_IDENTIFIER,
    CONF_MOSQUE_NAME,
    CONF_MOSQUE_SLUG,
    CONF_PRE_ADHAN_MINUTES,
    CONF_PRE_IQAMAH_COUNTDOWN_SECONDS,
    CONF_PRE_IQAMAH_MINUTES,
    CONF_PROFILE_TYPE,
    CONF_RADIUS_KM,
    CONF_SEARCH_QUERY,
    CONF_SILENCE_MINUTES,
    CONF_SPECIAL_PRAYERS,
    CONF_SUHUR_WARNING_MINUTES,
    CONF_TIMEZONE,
    DEFAULT_IMSAK_OFFSET_MINUTES,
    DEFAULT_PRE_IQAMAH_COUNTDOWN_SECONDS,
    DEFAULT_RADIUS_KM,
    DEFAULT_SILENCE_MINUTES,
    DOMAIN,
    MODE_MANUAL,
    MODE_MOSQUE_SYNC,
    WAQTI_HOME_URL,
    build_user_agent,
)
from .flow_helpers import (
    build_automation_leads_schema,
    build_calculation_overrides_schema,
    build_iqamah_rules_schema,
    build_jumuah_schema,
    build_manual_schema,
    build_mosque_select_schema,
    build_mosque_sync_schema,
    build_special_prayers_schema,
    map_flow_api_error,
    option_to_asr_method,
    option_to_fajr_mode,
    parse_calculation_overrides_input,
    validate_and_parse_iqamah_rules,
    validate_and_parse_jumuah,
    validate_and_parse_special_prayers,
)


class WaqtiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle initial setup and reconfiguration for Waqti Prayer Times & Mosque Sync."""

    VERSION = 1

    def __init__(self) -> None:
        self._mosque_search_hits: list[MosqueSearchHit] = []

    def _create_client(self) -> WaqtiApiClient:
        return WaqtiApiClient(
            session=async_get_clientsession(self.hass),
            user_agent=build_user_agent(),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> WaqtiOptionsFlow:
        """Create the options flow."""
        return WaqtiOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let user choose between Waqti Mosque Network Sync or Manual mode."""
        return self.async_show_menu(
            step_id="user",
            menu_options=[MODE_MOSQUE_SYNC, MODE_MANUAL],
            description_placeholders={"waqti_url": WAQTI_HOME_URL},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow reconfiguring mosque sync target or manual location/method."""
        entry = self._get_reconfigure_entry()
        if entry.data.get(CONF_MODE) == MODE_MOSQUE_SYNC:
            return await self.async_step_mosque_sync(user_input)
        return await self.async_step_manual(user_input)

    async def _finish_entry(
        self, unique_id: str, title: str, data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Create a new entry or update/reload an existing entry during reconfigure."""
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(),
                unique_id=unique_id,
                title=title,
                data=data,
            )
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=title, data=data)

    async def _async_validate_and_finish_mosque(
        self, client: WaqtiApiClient, identifier: str
    ) -> ConfigFlowResult:
        """Fetch MosqueProfile, verify prayer times endpoint, and create/update entry."""
        profile: MosqueProfile = await client.async_get_mosque(identifier)
        await client.async_get_day_times(
            latitude=profile.latitude,
            longitude=profile.longitude,
            timezone=profile.timezone,
            elevation=profile.elevation_meters,
            method=profile.base_method,
            overrides=profile.overrides or None,
            bound_nw_lat=profile.bound_nw_lat,
            bound_nw_lon=profile.bound_nw_lon,
            bound_se_lat=profile.bound_se_lat,
            bound_se_lon=profile.bound_se_lon,
            bounding_distance_km=profile.bounding_distance_km,
        )
        entry_data: dict[str, Any] = {
            CONF_MODE: MODE_MOSQUE_SYNC,
            CONF_MOSQUE_SLUG: profile.slug,
            CONF_MOSQUE_ID: profile.id,
            CONF_MOSQUE_NAME: profile.name,
        }
        return await self._finish_entry(f"mosque_{profile.slug}", profile.name, entry_data)

    async def async_step_mosque_sync(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure or reconfigure Waqti Mosque Network Sync."""
        errors: dict[str, str] = {}
        reconfigure_slug = (
            str(self._get_reconfigure_entry().data.get(CONF_MOSQUE_SLUG, ""))
            if self.source == SOURCE_RECONFIGURE
            else None
        )

        if user_input is not None:
            client = self._create_client()
            raw_id = str(user_input.get(CONF_MOSQUE_IDENTIFIER) or "").strip()
            query = str(user_input.get(CONF_SEARCH_QUERY) or "").strip()
            try:
                if raw_id:
                    return await self._async_validate_and_finish_mosque(client, raw_id)
                hits = await client.async_search_mosques(
                    lat=float(user_input[CONF_LATITUDE]),
                    lon=float(user_input[CONF_LONGITUDE]),
                    query=query or None,
                    radius_km=float(user_input.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)),
                    size=25,
                )
            except AbortFlow:
                raise
            except Exception as err:
                errors["base"] = map_flow_api_error(err)
            else:
                if hits:
                    self._mosque_search_hits = hits
                    return await self.async_step_mosque_select()
                errors["base"] = "no_mosques_found"

        return self.async_show_form(
            step_id="mosque_sync",
            data_schema=build_mosque_sync_schema(
                reconfigure_slug,
                float(self.hass.config.latitude),
                float(self.hass.config.longitude),
            ),
            errors=errors,
        )

    async def async_step_mosque_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select a mosque from nearby/keyword search results."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = self._create_client()
            try:
                return await self._async_validate_and_finish_mosque(
                    client, str(user_input[CONF_MOSQUE_SLUG])
                )
            except AbortFlow:
                raise
            except Exception as err:
                errors["base"] = map_flow_api_error(err)

        return self.async_show_form(
            step_id="mosque_select",
            data_schema=build_mosque_select_schema(self._mosque_search_hits),
            errors=errors,
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Configure or reconfigure local Manual Home / Mosque calculation."""
        errors: dict[str, str] = {}
        existing_data = (
            dict(self._get_reconfigure_entry().data) if self.source == SOURCE_RECONFIGURE else {}
        )

        if user_input is not None:
            tz_input = str(user_input[CONF_TIMEZONE]).strip()
            try:
                ZoneInfo(tz_input)
            except (ZoneInfoNotFoundError, ValueError):
                errors[CONF_TIMEZONE] = "invalid_timezone"

            if not errors:
                lat = float(user_input[CONF_LATITUDE])
                lon = float(user_input[CONF_LONGITUDE])
                elev = float(user_input[CONF_ELEVATION])
                method = sanitize_calculation_method(str(user_input[CONF_METHOD]))
                asr_method = option_to_asr_method(str(user_input[CONF_ASR_METHOD]))
                fajr_mode = option_to_fajr_mode(str(user_input[CONF_FAJR_MODE]))
                name = str(user_input[CONF_NAME]).strip() or f"Waqti ({method})"
                try:
                    await self._create_client().async_get_day_times(
                        latitude=lat,
                        longitude=lon,
                        timezone=tz_input,
                        elevation=elev,
                        method=method,
                        overrides={"asrMethod": asr_method, "fajrMode": fajr_mode},
                    )
                except Exception as err:
                    errors["base"] = map_flow_api_error(err)
                else:
                    entry_data: dict[str, Any] = {
                        CONF_MODE: MODE_MANUAL,
                        CONF_NAME: name,
                        CONF_LATITUDE: lat,
                        CONF_LONGITUDE: lon,
                        CONF_ELEVATION: elev,
                        CONF_TIMEZONE: tz_input,
                        CONF_METHOD: method,
                        CONF_ASR_METHOD: asr_method,
                        CONF_FAJR_MODE: fajr_mode,
                        CONF_PROFILE_TYPE: str(user_input[CONF_PROFILE_TYPE]),
                    }
                    unique_id = f"manual_{round(lat, 4)}_{round(lon, 4)}_{method.lower()}"
                    return await self._finish_entry(unique_id, name, entry_data)

        return self.async_show_form(
            step_id="manual",
            data_schema=build_manual_schema(existing_data, self.hass.config),
            errors=errors,
        )


class WaqtiOptionsFlow(OptionsFlow):
    """Handle options flow for automation leads, overrides, Iqamah, and Jumu'ah."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show options menu (or directly show leads for Mosque Sync mode)."""
        if self.config_entry.data.get(CONF_MODE) == MODE_MOSQUE_SYNC:
            return await self.async_step_automation_leads(user_input)

        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "automation_leads",
                "calculation_overrides",
                "iqamah_rules",
                "jumuah_settings",
                "special_prayers",
            ],
        )

    def _synced_profile(self) -> MosqueProfile | None:
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime is None:
            return None
        coord_data = getattr(runtime.coordinator, "data", None)
        if coord_data is None:
            return None
        profile = getattr(coord_data, "mosque_profile", None)
        return profile if isinstance(profile, MosqueProfile) else None

    async def async_step_automation_leads(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure pre-Adhan, pre-Iqamah, countdown, Imsak, Suhur, and silence times."""
        opts = dict(self.config_entry.options)
        mosque = self._synced_profile()
        use_synced = (
            self.config_entry.data.get(CONF_MODE) == MODE_MOSQUE_SYNC and mosque is not None
        )
        default_imsak = (
            mosque.imsak_offset_minutes
            if use_synced and mosque is not None
            else DEFAULT_IMSAK_OFFSET_MINUTES
        )
        default_countdown = (
            mosque.pre_iqamah_countdown_seconds
            if use_synced and mosque is not None
            else DEFAULT_PRE_IQAMAH_COUNTDOWN_SECONDS
        )
        default_silence = (
            mosque.silence_duration_minutes
            if use_synced and mosque is not None
            else DEFAULT_SILENCE_MINUTES
        )

        if user_input is not None:
            opts[CONF_PRE_ADHAN_MINUTES] = int(user_input[CONF_PRE_ADHAN_MINUTES])
            opts[CONF_PRE_IQAMAH_MINUTES] = int(user_input[CONF_PRE_IQAMAH_MINUTES])
            for opt_key in (CONF_PRE_IQAMAH_COUNTDOWN_SECONDS, CONF_IMSAK_OFFSET_MINUTES):
                if opt_key in user_input:
                    opts[opt_key] = int(user_input[opt_key])
            opts[CONF_SUHUR_WARNING_MINUTES] = int(user_input[CONF_SUHUR_WARNING_MINUTES])
            opts[CONF_SILENCE_MINUTES] = int(user_input[CONF_SILENCE_MINUTES])
            return self.async_create_entry(title="", data=opts)

        schema = build_automation_leads_schema(
            opts, default_imsak, default_countdown, default_silence
        )
        return self.async_show_form(step_id="automation_leads", data_schema=schema)

    async def async_step_calculation_overrides(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure manual CalculationOverrides parameters."""
        opts = dict(self.config_entry.options)
        if user_input is not None:
            return self.async_create_entry(
                title="", data=parse_calculation_overrides_input(opts, user_input)
            )
        return self.async_show_form(
            step_id="calculation_overrides",
            data_schema=build_calculation_overrides_schema(opts, dict(self.config_entry.data)),
        )

    async def async_step_iqamah_rules(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure local Iqamah offset/fixed rules in Manual mode."""
        opts = dict(self.config_entry.options)
        existing_rules = dict(opts.get(CONF_IQAMAH_RULES) or {})
        errors: dict[str, str] = {}
        if user_input is not None:
            new_rules, errors = validate_and_parse_iqamah_rules(user_input)
            if not errors:
                opts[CONF_IQAMAH_RULES] = new_rules
                return self.async_create_entry(title="", data=opts)

        return self.async_show_form(
            step_id="iqamah_rules",
            data_schema=build_iqamah_rules_schema(existing_rules),
            errors=errors,
        )

    async def async_step_jumuah_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure local Friday Jumu'ah shifts in Manual mode."""
        opts = dict(self.config_entry.options)
        existing_jumuah = dict(opts.get(CONF_JUMUAH) or {})
        errors: dict[str, str] = {}
        if user_input is not None:
            parsed_jumuah, errors = validate_and_parse_jumuah(user_input)
            if not errors:
                opts[CONF_JUMUAH] = parsed_jumuah
                return self.async_create_entry(title="", data=opts)

        return self.async_show_form(
            step_id="jumuah_settings",
            data_schema=build_jumuah_schema(existing_jumuah),
            errors=errors,
        )

    async def async_step_special_prayers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure optional Ramadan Taraweeh, Qiyam, and Eid prayers in Manual mode."""
        opts = dict(self.config_entry.options)
        existing = dict(opts.get(CONF_SPECIAL_PRAYERS) or {})
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned, errors = validate_and_parse_special_prayers(user_input)
            if not errors:
                opts[CONF_SPECIAL_PRAYERS] = cleaned
                return self.async_create_entry(title="", data=opts)

        return self.async_show_form(
            step_id="special_prayers",
            data_schema=build_special_prayers_schema(existing),
            errors=errors,
        )
