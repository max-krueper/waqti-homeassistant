"""Schema builders and validators for Waqti config and options flows."""

from __future__ import annotations

from datetime import date as dt_date
from typing import Any, Literal

import voluptuous as vol
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_NAME
from homeassistant.core_config import Config as HassConfig
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    CALCULATION_METHODS,
    END_ISHAA_METHODS,
    FAJR_HIGH_LAT_METHODS,
    ISHAA_HIGH_LAT_METHODS,
    ROUNDING_MODES,
    MosqueSearchHit,
    WaqtiConnectionError,
    WaqtiNotFoundError,
    WaqtiRateLimitError,
    WaqtiValidationError,
    parse_hhmm,
    sanitize_calculation_method,
)
from .const import (
    CONF_ASR_METHOD,
    CONF_DATE_ADJUSTMENT,
    CONF_EID_ADHA_DATE,
    CONF_EID_ADHA_SALAH_TIME,
    CONF_EID_ADHA_TAKBIRAT_TIME,
    CONF_EID_FITR_DATE,
    CONF_EID_FITR_SALAH_TIME,
    CONF_EID_FITR_TAKBIRAT_TIME,
    CONF_ELEVATION,
    CONF_END_ISHAA_METHOD,
    CONF_FAJR_ANGLE,
    CONF_FAJR_HIGH_LAT_METHOD,
    CONF_FAJR_MODE,
    CONF_IMSAK_OFFSET_MINUTES,
    CONF_ISHAA_ANGLE,
    CONF_ISHAA_HIGH_LAT_METHOD,
    CONF_JUMUAH_2_ENABLED,
    CONF_JUMUAH_2_IQAMAH_TIME,
    CONF_JUMUAH_2_KHUTBAH_TIME,
    CONF_JUMUAH_3_ENABLED,
    CONF_JUMUAH_3_IQAMAH_TIME,
    CONF_JUMUAH_3_KHUTBAH_TIME,
    CONF_JUMUAH_ENABLED,
    CONF_JUMUAH_IQAMAH_TIME,
    CONF_JUMUAH_KHUTBAH_TIME,
    CONF_METHOD,
    CONF_MOSQUE_IDENTIFIER,
    CONF_MOSQUE_SLUG,
    CONF_OVERRIDES,
    CONF_PRE_ADHAN_MINUTES,
    CONF_PRE_IQAMAH_COUNTDOWN_SECONDS,
    CONF_PRE_IQAMAH_MINUTES,
    CONF_PROFILE_TYPE,
    CONF_QIYAM_TIME,
    CONF_RADIUS_KM,
    CONF_ROUNDING,
    CONF_SEARCH_QUERY,
    CONF_SECURITY_ASR,
    CONF_SECURITY_DHUHR,
    CONF_SECURITY_FAJR,
    CONF_SECURITY_ISHAA,
    CONF_SECURITY_MAGHRIB,
    CONF_SECURITY_SHURUK,
    CONF_SILENCE_MINUTES,
    CONF_SUHUR_WARNING_MINUTES,
    CONF_TARAWEEH_TIME,
    CONF_TIMEZONE,
    DEFAULT_ASR_METHOD,
    DEFAULT_FAJR_MODE,
    DEFAULT_METHOD,
    DEFAULT_PRE_ADHAN_MINUTES,
    DEFAULT_PRE_IQAMAH_MINUTES,
    DEFAULT_RADIUS_KM,
    DEFAULT_SUHUR_WARNING_MINUTES,
    IQAMAH_PRAYER_SLOTS,
    PROFILE_HOME,
    PROFILE_MOSQUE,
)

DEFAULT_OPTION = "__default__"

ASR_SELECTOR_OPTIONS: tuple[str, ...] = ("one_shadow_length", "two_shadow_length")
FAJR_MODE_SELECTOR_OPTIONS: tuple[str, ...] = ("standard", "ihtiyat")


def asr_method_to_option(value: str | None) -> str:
    """Convert canonical Waqti asrMethod to lowercase selector translation key."""
    if value in ("TwoShadowLength", "two_shadow_length"):
        return "two_shadow_length"
    return "one_shadow_length"


def option_to_asr_method(value: str | None) -> str:
    """Convert selector translation key back to canonical Waqti asrMethod."""
    if value in ("TwoShadowLength", "two_shadow_length"):
        return "TwoShadowLength"
    return DEFAULT_ASR_METHOD


def fajr_mode_to_option(value: str | None) -> str:
    """Convert canonical Waqti fajrMode to lowercase selector translation key."""
    return "ihtiyat" if value in ("Ihtiyat", "ihtiyat") else "standard"


def option_to_fajr_mode(value: str | None) -> str:
    """Convert selector translation key back to canonical Waqti fajrMode."""
    return "Ihtiyat" if value in ("Ihtiyat", "ihtiyat") else DEFAULT_FAJR_MODE


_ROUNDING_API_KEYS: tuple[str, ...] = (
    "roundingFajr",
    "roundingShuruk",
    "roundingDhuhr",
    "roundingAsr",
    "roundingMaghrib",
    "roundingIshaa",
)
_SECURITY_SLOTS: tuple[tuple[str, str], ...] = (
    ("fajr", CONF_SECURITY_FAJR),
    ("shuruk", CONF_SECURITY_SHURUK),
    ("dhuhr", CONF_SECURITY_DHUHR),
    ("asr", CONF_SECURITY_ASR),
    ("maghreb", CONF_SECURITY_MAGHRIB),
    ("ishaa", CONF_SECURITY_ISHAA),
)
_OPTIONAL_OVERRIDE_KEYS: tuple[tuple[str, str], ...] = (
    (CONF_FAJR_HIGH_LAT_METHOD, "fajrMethod"),
    (CONF_ISHAA_HIGH_LAT_METHOD, "ishaaMethod"),
    (CONF_END_ISHAA_METHOD, "endIshaaMethod"),
)
_SPECIAL_TIME_FIELDS: tuple[str, ...] = (
    CONF_TARAWEEH_TIME,
    CONF_QIYAM_TIME,
    CONF_EID_FITR_TAKBIRAT_TIME,
    CONF_EID_FITR_SALAH_TIME,
    CONF_EID_ADHA_TAKBIRAT_TIME,
    CONF_EID_ADHA_SALAH_TIME,
)
_SPECIAL_DATE_FIELDS: tuple[str, ...] = (CONF_EID_FITR_DATE, CONF_EID_ADHA_DATE)


def _num_box(min_val: float, max_val: float, step: float | Literal["any"] = 1.0) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=min_val, max=max_val, step=step, mode=NumberSelectorMode.BOX)
    )


def map_flow_api_error(err: Exception) -> str:
    """Map a Waqti API exception to a strings.json config_flow error key."""
    if isinstance(err, WaqtiNotFoundError):
        return "mosque_not_found"
    if isinstance(err, WaqtiValidationError):
        return "invalid_input"
    if isinstance(err, WaqtiRateLimitError):
        return "rate_limited"
    if isinstance(err, WaqtiConnectionError):
        return "cannot_connect"
    return "unknown"


def build_mosque_sync_schema(
    reconfigure_slug: str | None, default_lat: float, default_lon: float
) -> vol.Schema:
    """Build schema for searching or entering a Waqti mosque slug/URL."""
    return vol.Schema(
        {
            vol.Optional(CONF_MOSQUE_IDENTIFIER, default=reconfigure_slug or ""): TextSelector(),
            vol.Optional(CONF_SEARCH_QUERY, default=""): TextSelector(),
            vol.Optional(CONF_LATITUDE, default=default_lat): _num_box(-90.0, 90.0, "any"),
            vol.Optional(CONF_LONGITUDE, default=default_lon): _num_box(-180.0, 180.0, "any"),
            vol.Optional(CONF_RADIUS_KM, default=DEFAULT_RADIUS_KM): _num_box(1.0, 50.0, 1.0),
        }
    )


def build_mosque_select_schema(hits: list[MosqueSearchHit]) -> vol.Schema:
    """Build dropdown schema from mosque search hits."""
    options = [
        SelectOptionDict(
            value=hit.slug,
            label=(
                f"{hit.name} ({hit.city}, {hit.country_code}) [{hit.base_method}]"
                if hit.city
                else f"{hit.name} ({hit.country_code}) [{hit.base_method}]"
            ),
        )
        for hit in hits
    ]
    return vol.Schema(
        {
            vol.Required(CONF_MOSQUE_SLUG, default=options[0]["value"] if options else ""): (
                SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            )
        }
    )


def build_manual_schema(existing_data: dict[str, Any], hass_config: HassConfig) -> vol.Schema:
    """Build schema for Manual Home / Mosque calculation configuration."""
    return vol.Schema(
        {
            vol.Required(
                CONF_NAME,
                default=str(existing_data.get(CONF_NAME) or hass_config.location_name or "Waqti"),
            ): TextSelector(),
            vol.Required(
                CONF_LATITUDE,
                default=float(existing_data.get(CONF_LATITUDE, hass_config.latitude)),
            ): _num_box(-90.0, 90.0, "any"),
            vol.Required(
                CONF_LONGITUDE,
                default=float(existing_data.get(CONF_LONGITUDE, hass_config.longitude)),
            ): _num_box(-180.0, 180.0, "any"),
            vol.Required(
                CONF_ELEVATION,
                default=float(existing_data.get(CONF_ELEVATION, hass_config.elevation)),
            ): _num_box(-100.0, 6000.0, 1.0),
            vol.Required(
                CONF_TIMEZONE,
                default=str(existing_data.get(CONF_TIMEZONE) or hass_config.time_zone),
            ): TextSelector(),
            vol.Required(
                CONF_METHOD, default=str(existing_data.get(CONF_METHOD, DEFAULT_METHOD))
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(CALCULATION_METHODS), mode=SelectSelectorMode.DROPDOWN
                )
            ),
            vol.Required(
                CONF_ASR_METHOD,
                default=asr_method_to_option(
                    str(existing_data.get(CONF_ASR_METHOD, DEFAULT_ASR_METHOD))
                ),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(ASR_SELECTOR_OPTIONS),
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="asr_method",
                )
            ),
            vol.Required(
                CONF_FAJR_MODE,
                default=fajr_mode_to_option(
                    str(existing_data.get(CONF_FAJR_MODE, DEFAULT_FAJR_MODE))
                ),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(FAJR_MODE_SELECTOR_OPTIONS),
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="fajr_mode",
                )
            ),
            vol.Required(
                CONF_PROFILE_TYPE, default=str(existing_data.get(CONF_PROFILE_TYPE, PROFILE_HOME))
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[PROFILE_HOME, PROFILE_MOSQUE],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="profile_type",
                )
            ),
        }
    )


def build_automation_leads_schema(
    opts: dict[str, Any],
    default_imsak: int,
    default_countdown: int,
    default_silence: int,
) -> vol.Schema:
    """Build options schema for pre-Adhan, pre-Iqamah, countdown, Imsak, Suhur, and silence."""
    return vol.Schema(
        {
            vol.Required(
                CONF_PRE_ADHAN_MINUTES,
                default=int(opts.get(CONF_PRE_ADHAN_MINUTES, DEFAULT_PRE_ADHAN_MINUTES)),
            ): _num_box(0, 60, 1),
            vol.Required(
                CONF_PRE_IQAMAH_MINUTES,
                default=int(opts.get(CONF_PRE_IQAMAH_MINUTES, DEFAULT_PRE_IQAMAH_MINUTES)),
            ): _num_box(0, 60, 1),
            vol.Optional(
                CONF_PRE_IQAMAH_COUNTDOWN_SECONDS,
                default=int(opts.get(CONF_PRE_IQAMAH_COUNTDOWN_SECONDS, default_countdown)),
            ): _num_box(0, 300, 5),
            vol.Optional(
                CONF_IMSAK_OFFSET_MINUTES,
                default=int(opts.get(CONF_IMSAK_OFFSET_MINUTES, default_imsak)),
            ): _num_box(0, 60, 1),
            vol.Required(
                CONF_SUHUR_WARNING_MINUTES,
                default=int(opts.get(CONF_SUHUR_WARNING_MINUTES, DEFAULT_SUHUR_WARNING_MINUTES)),
            ): _num_box(0, 120, 5),
            vol.Required(
                CONF_SILENCE_MINUTES,
                default=int(opts.get(CONF_SILENCE_MINUTES, default_silence)),
            ): _num_box(1, 45, 1),
        }
    )


def parse_calculation_overrides_input(
    opts: dict[str, Any], user_input: dict[str, Any]
) -> dict[str, Any]:
    """Build updated options dictionary from calculation overrides form submission."""
    updated = dict(opts)
    updated[CONF_METHOD] = sanitize_calculation_method(str(user_input[CONF_METHOD]))
    updated[CONF_ASR_METHOD] = option_to_asr_method(str(user_input[CONF_ASR_METHOD]))
    updated[CONF_FAJR_MODE] = option_to_fajr_mode(str(user_input[CONF_FAJR_MODE]))

    new_overrides: dict[str, Any] = {}
    for form_key, api_key in ((CONF_FAJR_ANGLE, "fajrAngle"), (CONF_ISHAA_ANGLE, "ishaaAngle")):
        if user_input.get(form_key) not in (None, ""):
            new_overrides[api_key] = float(user_input[form_key])

    for form_key, api_key in _OPTIONAL_OVERRIDE_KEYS:
        value = user_input.get(form_key)
        if value != DEFAULT_OPTION:
            new_overrides[api_key] = str(value)

    rounding_val = str(user_input.get(CONF_ROUNDING, DEFAULT_OPTION))
    if rounding_val != DEFAULT_OPTION:
        for key in _ROUNDING_API_KEYS:
            new_overrides[key] = rounding_val

    date_adj = int(user_input.get(CONF_DATE_ADJUSTMENT, 0))
    if date_adj != 0:
        new_overrides["dateAdjustment"] = date_adj

    sec_payload = {
        api_key: float(user_input.get(form_key, 0.0))
        for api_key, form_key in _SECURITY_SLOTS
        if float(user_input.get(form_key, 0.0)) != 0.0
    }
    if sec_payload:
        new_overrides["methodSecurity"] = sec_payload

    updated[CONF_OVERRIDES] = new_overrides
    return updated


def build_calculation_overrides_schema(
    opts: dict[str, Any], entry_data: dict[str, Any]
) -> vol.Schema:
    """Build options schema for manual CalculationOverrides parameters."""
    existing_overrides = dict(opts.get(CONF_OVERRIDES) or {})
    existing_sec = dict(existing_overrides.get("methodSecurity") or {})

    current_method = str(opts.get(CONF_METHOD) or entry_data.get(CONF_METHOD) or DEFAULT_METHOD)
    current_asr = str(
        opts.get(CONF_ASR_METHOD) or entry_data.get(CONF_ASR_METHOD) or DEFAULT_ASR_METHOD
    )
    current_fajr = str(
        opts.get(CONF_FAJR_MODE) or entry_data.get(CONF_FAJR_MODE) or DEFAULT_FAJR_MODE
    )

    schema_dict: dict[Any, Any] = {
        vol.Required(CONF_METHOD, default=current_method): SelectSelector(
            SelectSelectorConfig(
                options=list(CALCULATION_METHODS), mode=SelectSelectorMode.DROPDOWN
            )
        ),
        vol.Required(CONF_ASR_METHOD, default=asr_method_to_option(current_asr)): SelectSelector(
            SelectSelectorConfig(
                options=list(ASR_SELECTOR_OPTIONS),
                mode=SelectSelectorMode.DROPDOWN,
                translation_key="asr_method",
            )
        ),
        vol.Required(CONF_FAJR_MODE, default=fajr_mode_to_option(current_fajr)): SelectSelector(
            SelectSelectorConfig(
                options=list(FAJR_MODE_SELECTOR_OPTIONS),
                mode=SelectSelectorMode.DROPDOWN,
                translation_key="fajr_mode",
            )
        ),
        vol.Optional(
            CONF_FAJR_ANGLE,
            description={"suggested_value": existing_overrides.get("fajrAngle")},
        ): _num_box(10.0, 25.0, 0.5),
        vol.Optional(
            CONF_ISHAA_ANGLE,
            description={"suggested_value": existing_overrides.get("ishaaAngle")},
        ): _num_box(10.0, 25.0, 0.5),
        vol.Required(
            CONF_FAJR_HIGH_LAT_METHOD,
            default=str(existing_overrides.get("fajrMethod") or DEFAULT_OPTION),
        ): SelectSelector(
            SelectSelectorConfig(
                options=[DEFAULT_OPTION, *FAJR_HIGH_LAT_METHODS],
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(
            CONF_ISHAA_HIGH_LAT_METHOD,
            default=str(existing_overrides.get("ishaaMethod") or DEFAULT_OPTION),
        ): SelectSelector(
            SelectSelectorConfig(
                options=[DEFAULT_OPTION, *ISHAA_HIGH_LAT_METHODS],
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(
            CONF_END_ISHAA_METHOD,
            default=str(existing_overrides.get("endIshaaMethod") or DEFAULT_OPTION),
        ): SelectSelector(
            SelectSelectorConfig(
                options=[DEFAULT_OPTION, *END_ISHAA_METHODS],
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(
            CONF_ROUNDING,
            default=str(existing_overrides.get("roundingFajr") or DEFAULT_OPTION),
        ): SelectSelector(
            SelectSelectorConfig(
                options=[DEFAULT_OPTION, *ROUNDING_MODES],
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(
            CONF_DATE_ADJUSTMENT, default=int(existing_overrides.get("dateAdjustment", 0))
        ): _num_box(-2, 2, 1),
    }
    for api_key, form_key in _SECURITY_SLOTS:
        schema_dict[vol.Required(form_key, default=float(existing_sec.get(api_key, 0.0)))] = (
            _num_box(-30.0, 30.0, 1.0)
        )
    return vol.Schema(schema_dict)


def validate_and_parse_iqamah_rules(
    user_input: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Validate and serialize manual per-prayer Iqamah rules."""
    new_rules: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    for slot in IQAMAH_PRAYER_SLOTS:
        mode = str(user_input[f"{slot}_mode"])
        offset = int(user_input.get(f"{slot}_offset", 15))
        fixed_raw = str(user_input.get(f"{slot}_fixed") or "").strip()
        if mode == "fixed" and parse_hhmm(fixed_raw) is None:
            errors[f"{slot}_fixed"] = "invalid_time_format"
        new_rules[slot] = {
            "mode": mode,
            "offsetMinutes": offset,
            "fixedTime": fixed_raw or None,
        }
    return new_rules, errors


def build_iqamah_rules_schema(existing_rules: dict[str, Any]) -> vol.Schema:
    """Build schema for per-prayer manual Iqamah offsets/fixed times."""
    schema_dict: dict[Any, Any] = {}
    for slot in IQAMAH_PRAYER_SLOTS:
        slot_existing = existing_rules.get(slot) or {}
        mode_options = (
            ["none", "offset", "fixed", "before_shuruk"]
            if slot == "fajr"
            else ["none", "offset", "fixed"]
        )
        raw_offset = slot_existing.get("offsetMinutes")
        schema_dict[
            vol.Required(f"{slot}_mode", default=str(slot_existing.get("mode", "none")))
        ] = SelectSelector(
            SelectSelectorConfig(
                options=mode_options,
                mode=SelectSelectorMode.DROPDOWN,
                translation_key="iqamah_mode",
            )
        )
        schema_dict[
            vol.Required(
                f"{slot}_offset", default=int(raw_offset) if raw_offset is not None else 15
            )
        ] = _num_box(0, 180, 1)
        schema_dict[
            vol.Optional(f"{slot}_fixed", default=str(slot_existing.get("fixedTime") or ""))
        ] = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
    return vol.Schema(schema_dict)


def validate_and_parse_jumuah(
    user_input: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate and serialize manual Friday Jumu'ah shift settings."""
    errors: dict[str, str] = {}
    enabled = bool(user_input[CONF_JUMUAH_ENABLED])
    shifts = (
        (enabled, CONF_JUMUAH_KHUTBAH_TIME, CONF_JUMUAH_IQAMAH_TIME, "13:00", "13:30"),
        (
            enabled and bool(user_input.get(CONF_JUMUAH_2_ENABLED, False)),
            CONF_JUMUAH_2_KHUTBAH_TIME,
            CONF_JUMUAH_2_IQAMAH_TIME,
            "13:45",
            "14:15",
        ),
        (
            enabled and bool(user_input.get(CONF_JUMUAH_3_ENABLED, False)),
            CONF_JUMUAH_3_KHUTBAH_TIME,
            CONF_JUMUAH_3_IQAMAH_TIME,
            "14:30",
            "15:00",
        ),
    )
    parsed: dict[str, Any] = {
        CONF_JUMUAH_ENABLED: enabled,
        CONF_JUMUAH_2_ENABLED: bool(user_input.get(CONF_JUMUAH_2_ENABLED, False)),
        CONF_JUMUAH_3_ENABLED: bool(user_input.get(CONF_JUMUAH_3_ENABLED, False)),
    }
    for active, kh_key, iq_key, def_kh, def_iq in shifts:
        kh = str(user_input.get(kh_key) or "").strip()
        iq = str(user_input.get(iq_key) or "").strip()
        if active:
            if parse_hhmm(kh) is None:
                errors[kh_key] = "invalid_time_format"
            if parse_hhmm(iq) is None:
                errors[iq_key] = "invalid_time_format"
        parsed[kh_key] = kh or def_kh
        parsed[iq_key] = iq or def_iq
    return parsed, errors


def build_jumuah_schema(existing_jumuah: dict[str, Any]) -> vol.Schema:
    """Build schema for configuring up to 3 Friday Jumu'ah shifts."""
    return vol.Schema(
        {
            vol.Required(
                CONF_JUMUAH_ENABLED, default=bool(existing_jumuah.get(CONF_JUMUAH_ENABLED, False))
            ): BooleanSelector(),
            vol.Required(
                CONF_JUMUAH_KHUTBAH_TIME,
                default=str(existing_jumuah.get(CONF_JUMUAH_KHUTBAH_TIME, "13:00")),
            ): TextSelector(),
            vol.Required(
                CONF_JUMUAH_IQAMAH_TIME,
                default=str(existing_jumuah.get(CONF_JUMUAH_IQAMAH_TIME, "13:30")),
            ): TextSelector(),
            vol.Optional(
                CONF_JUMUAH_2_ENABLED,
                default=bool(existing_jumuah.get(CONF_JUMUAH_2_ENABLED, False)),
            ): BooleanSelector(),
            vol.Optional(
                CONF_JUMUAH_2_KHUTBAH_TIME,
                default=str(existing_jumuah.get(CONF_JUMUAH_2_KHUTBAH_TIME, "13:45")),
            ): TextSelector(),
            vol.Optional(
                CONF_JUMUAH_2_IQAMAH_TIME,
                default=str(existing_jumuah.get(CONF_JUMUAH_2_IQAMAH_TIME, "14:15")),
            ): TextSelector(),
            vol.Optional(
                CONF_JUMUAH_3_ENABLED,
                default=bool(existing_jumuah.get(CONF_JUMUAH_3_ENABLED, False)),
            ): BooleanSelector(),
            vol.Optional(
                CONF_JUMUAH_3_KHUTBAH_TIME,
                default=str(existing_jumuah.get(CONF_JUMUAH_3_KHUTBAH_TIME, "14:30")),
            ): TextSelector(),
            vol.Optional(
                CONF_JUMUAH_3_IQAMAH_TIME,
                default=str(existing_jumuah.get(CONF_JUMUAH_3_IQAMAH_TIME, "15:00")),
            ): TextSelector(),
        }
    )


def _is_valid_iso_date(raw_val: str) -> bool:
    """Return True if raw_val is a strict YYYY-MM-DD calendar date."""
    if len(raw_val) != 10:
        return False
    try:
        dt_date.fromisoformat(raw_val)
    except ValueError:
        return False
    return True


def validate_and_parse_special_prayers(
    user_input: dict[str, Any],
) -> tuple[dict[str, str], dict[str, str]]:
    """Validate and serialize Taraweeh, Qiyam, and Eid prayer schedules."""
    cleaned: dict[str, str] = {}
    errors: dict[str, str] = {}

    for field_name in _SPECIAL_TIME_FIELDS:
        raw_val = str(user_input.get(field_name) or "").strip()
        if not raw_val:
            continue
        if parse_hhmm(raw_val) is None:
            errors[field_name] = "invalid_time_format"
        else:
            cleaned[field_name] = raw_val

    for field_name in _SPECIAL_DATE_FIELDS:
        raw_val = str(user_input.get(field_name) or "").strip()
        if not raw_val:
            continue
        if _is_valid_iso_date(raw_val):
            cleaned[field_name] = raw_val
        else:
            errors[field_name] = "invalid_date_format"

    for date_key, tak_key, salah_key in (
        (CONF_EID_FITR_DATE, CONF_EID_FITR_TAKBIRAT_TIME, CONF_EID_FITR_SALAH_TIME),
        (CONF_EID_ADHA_DATE, CONF_EID_ADHA_TAKBIRAT_TIME, CONF_EID_ADHA_SALAH_TIME),
    ):
        if (cleaned.get(date_key) or cleaned.get(tak_key)) and salah_key not in cleaned:
            errors.setdefault(salah_key, "invalid_time_format")

    return cleaned, errors


def build_special_prayers_schema(existing: dict[str, Any]) -> vol.Schema:
    """Build schema for Ramadan Taraweeh, Qiyam, and Eid prayer timings."""
    return vol.Schema(
        {
            vol.Optional(field_name, default=str(existing.get(field_name) or "")): TextSelector()
            for field_name in (
                CONF_TARAWEEH_TIME,
                CONF_QIYAM_TIME,
                CONF_EID_FITR_DATE,
                CONF_EID_FITR_TAKBIRAT_TIME,
                CONF_EID_FITR_SALAH_TIME,
                CONF_EID_ADHA_DATE,
                CONF_EID_ADHA_TAKBIRAT_TIME,
                CONF_EID_ADHA_SALAH_TIME,
            )
        }
    )
