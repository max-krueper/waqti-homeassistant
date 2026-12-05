"""Constants and helper builders for the Waqti integration."""

from __future__ import annotations

from typing import Final

# --- Integration Identity & URLs ---

DOMAIN: Final = "waqti"
INTEGRATION_VERSION: Final = "0.1.0"
ATTRIBUTION: Final = "Data provided by Waqti (https://www.waqti.app)"

WAQTI_HOME_URL: Final = "https://www.waqti.app"
WAQTI_MOSQUE_URL_TEMPLATE: Final = "https://www.waqti.app/mosques/{slug}"

# --- Operating & Profile Modes ---

CONF_MODE: Final = "mode"
MODE_MOSQUE_SYNC: Final = "mosque_sync"
MODE_MANUAL: Final = "manual"

CONF_PROFILE_TYPE: Final = "profile_type"
PROFILE_HOME: Final = "home"
PROFILE_MOSQUE: Final = "mosque"

# --- Mosque Search & Identity Config Keys ---

CONF_MOSQUE_IDENTIFIER: Final = "mosque_identifier"
CONF_MOSQUE_SLUG: Final = "mosque_slug"
CONF_MOSQUE_ID: Final = "mosque_id"
CONF_MOSQUE_NAME: Final = "mosque_name"
CONF_SEARCH_QUERY: Final = "search_query"
CONF_RADIUS_KM: Final = "radius_km"

# --- Astronomical & Fiqh Override Config Keys ---

CONF_ELEVATION: Final = "elevation"
CONF_TIMEZONE: Final = "timezone"
CONF_METHOD: Final = "method"
CONF_ASR_METHOD: Final = "asr_method"
CONF_FAJR_MODE: Final = "fajr_mode"
CONF_OVERRIDES: Final = "overrides"

CONF_FAJR_ANGLE: Final = "fajr_angle"
CONF_ISHAA_ANGLE: Final = "ishaa_angle"
CONF_FAJR_HIGH_LAT_METHOD: Final = "fajr_method"
CONF_ISHAA_HIGH_LAT_METHOD: Final = "ishaa_method"
CONF_END_ISHAA_METHOD: Final = "end_ishaa_method"
CONF_ROUNDING: Final = "rounding"
CONF_DATE_ADJUSTMENT: Final = "date_adjustment"
CONF_SECURITY_FAJR: Final = "security_fajr"
CONF_SECURITY_SHURUK: Final = "security_shuruk"
CONF_SECURITY_DHUHR: Final = "security_dhuhr"
CONF_SECURITY_ASR: Final = "security_asr"
CONF_SECURITY_MAGHRIB: Final = "security_maghrib"
CONF_SECURITY_ISHAA: Final = "security_ishaa"

# --- Iqamah, Jumu'ah & Special Prayers Config Keys ---

CONF_IQAMAH_RULES: Final = "iqamah_rules"
CONF_JUMUAH: Final = "jumuah"
CONF_JUMUAH_ENABLED: Final = "jumuah_enabled"
CONF_JUMUAH_KHUTBAH_TIME: Final = "jumuah_khutbah_time"
CONF_JUMUAH_IQAMAH_TIME: Final = "jumuah_iqamah_time"
CONF_JUMUAH_2_ENABLED: Final = "jumuah_2_enabled"
CONF_JUMUAH_2_KHUTBAH_TIME: Final = "jumuah_2_khutbah_time"
CONF_JUMUAH_2_IQAMAH_TIME: Final = "jumuah_2_iqamah_time"
CONF_JUMUAH_3_ENABLED: Final = "jumuah_3_enabled"
CONF_JUMUAH_3_KHUTBAH_TIME: Final = "jumuah_3_khutbah_time"
CONF_JUMUAH_3_IQAMAH_TIME: Final = "jumuah_3_iqamah_time"

CONF_SPECIAL_PRAYERS: Final = "special_prayers"
CONF_TARAWEEH_TIME: Final = "taraweeh_time"
CONF_QIYAM_TIME: Final = "qiyam_time"
CONF_EID_FITR_DATE: Final = "eid_fitr_date"
CONF_EID_FITR_TAKBIRAT_TIME: Final = "eid_fitr_takbirat_time"
CONF_EID_FITR_SALAH_TIME: Final = "eid_fitr_salah_time"
CONF_EID_ADHA_DATE: Final = "eid_adha_date"
CONF_EID_ADHA_TAKBIRAT_TIME: Final = "eid_adha_takbirat_time"
CONF_EID_ADHA_SALAH_TIME: Final = "eid_adha_salah_time"

# --- Automation Lead & Silence Option Keys ---

CONF_PRE_ADHAN_MINUTES: Final = "pre_adhan_minutes"
CONF_PRE_IQAMAH_MINUTES: Final = "pre_iqamah_minutes"
CONF_PRE_IQAMAH_COUNTDOWN_SECONDS: Final = "pre_iqamah_countdown_seconds"
CONF_IMSAK_OFFSET_MINUTES: Final = "imsak_offset_minutes"
CONF_SUHUR_WARNING_MINUTES: Final = "suhur_warning_minutes"
CONF_SILENCE_MINUTES: Final = "silence_minutes"

# --- Default Calculation & Timing Values ---

DEFAULT_METHOD: Final = "Ihtiyat"
DEFAULT_ASR_METHOD: Final = "OneShadowLength"
DEFAULT_FAJR_MODE: Final = "Standard"
DEFAULT_RADIUS_KM: Final = 25.0

DEFAULT_PRE_ADHAN_MINUTES: Final = 10
DEFAULT_PRE_IQAMAH_MINUTES: Final = 5
DEFAULT_PRE_IQAMAH_COUNTDOWN_SECONDS: Final = 0
DEFAULT_IMSAK_OFFSET_MINUTES: Final = 10
DEFAULT_SUHUR_WARNING_MINUTES: Final = 30
DEFAULT_SILENCE_MINUTES: Final = 12

# --- Storage, Guards & Services ---

STORAGE_VERSION: Final = 1

MAX_EVENT_STALENESS_SECONDS: Final = 90
REFRESH_COOLDOWN_SECONDS: Final = 30
SERVICE_REFRESH_SCHEDULE: Final = "refresh_schedule"
ATTR_ENTRY_ID: Final = "entry_id"
ISSUE_MOSQUE_NOT_FOUND: Final = "mosque_not_found_{entry_id}"
ISSUE_POLAR_INVALID_TIMES: Final = "polar_invalid_times_{entry_id}"

# --- Events & Sensor Options ---

EVENT_WAQTI: Final = "waqti_event"
EVENT_TYPE_PRE_ADHAN: Final = "pre_adhan"
EVENT_TYPE_ADHAN: Final = "adhan"
EVENT_TYPE_PRE_IQAMAH: Final = "pre_iqamah"
EVENT_TYPE_PRE_IQAMAH_COUNTDOWN: Final = "pre_iqamah_countdown"
EVENT_TYPE_IQAMAH: Final = "iqamah"
EVENT_TYPE_IMSAK: Final = "imsak"
EVENT_TYPE_SUHUR_WARNING: Final = "suhur_warning"
EVENT_TYPE_IFTAR: Final = "iftar"
EVENT_TYPE_JUMUAH_KHUTBAH: Final = "jumuah_khutbah"
EVENT_TYPE_JUMUAH_IQAMAH: Final = "jumuah_iqamah"
EVENT_TYPE_THIRD_NIGHT_START: Final = "third_night_start"
EVENT_TYPE_TARAWEEH: Final = "taraweeh"
EVENT_TYPE_QIYAM: Final = "qiyam"
EVENT_TYPE_EID_TAKBIRAT: Final = "eid_takbirat"
EVENT_TYPE_EID_SALAH: Final = "eid_salah"
EVENT_TYPE_MOSQUE_ANNOUNCEMENT: Final = "mosque_announcement"

EVENT_TYPES: Final[tuple[str, ...]] = (
    EVENT_TYPE_PRE_ADHAN,
    EVENT_TYPE_ADHAN,
    EVENT_TYPE_PRE_IQAMAH,
    EVENT_TYPE_PRE_IQAMAH_COUNTDOWN,
    EVENT_TYPE_IQAMAH,
    EVENT_TYPE_IMSAK,
    EVENT_TYPE_SUHUR_WARNING,
    EVENT_TYPE_IFTAR,
    EVENT_TYPE_JUMUAH_KHUTBAH,
    EVENT_TYPE_JUMUAH_IQAMAH,
    EVENT_TYPE_THIRD_NIGHT_START,
    EVENT_TYPE_TARAWEEH,
    EVENT_TYPE_QIYAM,
    EVENT_TYPE_EID_TAKBIRAT,
    EVENT_TYPE_EID_SALAH,
    EVENT_TYPE_MOSQUE_ANNOUNCEMENT,
)

ADHAN_PRAYERS: Final[tuple[str, ...]] = ("fajr", "dhuhr", "asr", "maghrib", "ishaa")
IQAMAH_PRAYER_SLOTS: Final[tuple[str, ...]] = ("fajr", "dhuhr", "asr", "maghrib", "ishaa")

CURRENT_PRAYER_OPTIONS: Final[list[str]] = [
    "fajr",
    "shuruk",
    "duha",
    "istiwa",
    "dhuhr",
    "asr",
    "maghrib",
    "ishaa",
]

NEXT_PRAYER_OPTIONS: Final[list[str]] = [
    "fajr",
    "shuruk",
    "dhuhr",
    "asr",
    "maghrib",
    "ishaa",
    "jumuah",
]

TRIGGER_SUBTYPE_OPTIONS: Final[tuple[str, ...]] = (
    "any",
    "fajr",
    "dhuhr",
    "asr",
    "maghrib",
    "ishaa",
    "jumuah",
    "taraweeh",
    "qiyam",
    "eid",
    "announcement",
)


def build_user_agent() -> str:
    """Return the HTTP User-Agent string identifying this Waqti integration."""
    return f"WaqtiHomeAssistant/{INTEGRATION_VERSION} (+{WAQTI_HOME_URL}; HomeAssistant)"
