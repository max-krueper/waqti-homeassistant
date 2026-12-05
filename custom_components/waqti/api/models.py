"""Data models, parsers, and mosque Iqamah resolvers for the Waqti APIs."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from datetime import date as dt_date
from datetime import time as dt_time
from typing import Any
from urllib.parse import urlparse

from .exceptions import WaqtiValidationError

CALCULATION_METHODS: tuple[str, ...] = (
    "AqrabAlBiladAlNisb",
    "Polar",
    "Bosnia",
    "Mwl2007",
    "Mwl2009",
    "Ijtihad2022",
    "Diyanet",
    "UnityThirdNight",
    "DumRT",
    "DumRF",
    "DumCR",
    "UmmAlQura",
    "Kuwait",
    "Qatar",
    "Uae",
    "Bahrain",
    "Oman",
    "Morocco",
    "Algeria",
    "Tunisia",
    "Libya",
    "EgyptGeneralObservatory",
    "Astronomical",
    "Fifteen",
    "Twelve",
    "Dag2023",
    "Jakim",
    "KementerianAgama",
    "Fusul",
    "Ihtiyat",
    "Fazilet",
    "Custom",
)

ASR_METHODS: tuple[str, ...] = ("OneShadowLength", "TwoShadowLength")
FAJR_MODES: tuple[str, ...] = ("Standard", "Ihtiyat")
END_ISHAA_METHODS: tuple[str, ...] = ("Fajr", "HalfNight", "ThirdNight")
ROUNDING_MODES: tuple[str, ...] = ("Up", "Down", "Nearest", "None")
FAJR_HIGH_LAT_METHODS: tuple[str, ...] = (
    "YearAverage",
    "AstronomicalMidnight",
    "FixedMinutes",
    "Proportion45",
    "FixedLatitude45",
    "DITIB",
    "UnityThirdNight",
)
ISHAA_HIGH_LAT_METHODS: tuple[str, ...] = (
    "YearAverage",
    "Fusul",
    "FixedMinutes",
    "Proportion45",
    "FixedLatitude45",
    "DITIB",
    "UmmAlQura",
    "DiyanetFirstThirdNight",
    "Fazilet",
    "UnityThirdNight",
)

_LEGACY_IHTIYAT_ALIASES: frozenset[str] = frozenset(
    {"hanafi", "traditional", "ijtihad2025", "nientyminutes"}
)

HIJRI_MONTHS_EN: dict[int, str] = {
    1: "Muharram",
    2: "Safar",
    3: "Rabi' al-Awwal",
    4: "Rabi' al-Thani",
    5: "Jumada al-Ula",
    6: "Jumada al-Akhirah",
    7: "Rajab",
    8: "Sha'ban",
    9: "Ramadan",
    10: "Shawwal",
    11: "Dhu al-Qi'dah",
    12: "Dhu al-Hijjah",
}

HIJRI_MONTHS_AR: dict[int, str] = {
    1: "محرم",
    2: "صفر",
    3: "ربيع الأول",
    4: "ربيع الآخر",
    5: "جمادى الأولى",
    6: "جمادى الآخرة",
    7: "رجب",
    8: "شعبان",
    9: "رمضان",
    10: "شوال",
    11: "ذو القعدة",
    12: "ذو الحجة",
}

_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)
_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")
_MAX_LOGO_DATA_URI_CHARS = 200_000
_MAX_LOGO_DECODED_BYTES = 131_072


def _detect_data_uri_mime(trimmed: str) -> str | None:
    """Return supported raster image MIME type when data URI header is valid."""
    lower = trimmed.lower()
    if lower.startswith("data:image/png;base64,"):
        return "image/png"
    if lower.startswith(("data:image/jpeg;base64,", "data:image/jpg;base64,")):
        return "image/jpeg"
    return None


def _detect_magic_mime(decoded: bytes) -> str | None:
    """Verify actual PNG or JPEG magic bytes inside decoded logo payload."""
    if decoded[:4] == b"\x89PNG":
        return "image/png"
    if decoded[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def decode_logo_data_uri(raw: str | None) -> tuple[str, bytes] | None:
    """Decode and validate a base64 PNG/JPEG data URI (SVG intentionally disallowed)."""
    if not raw or not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed or len(trimmed) > _MAX_LOGO_DATA_URI_CHARS:
        return None
    if _detect_data_uri_mime(trimmed) is None:
        return None

    _, _, b64_part = trimmed.partition("base64,")
    compact = re.sub(r"\s+", "", b64_part)
    if not compact:
        return None
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return None

    if not 8 <= len(decoded) <= _MAX_LOGO_DECODED_BYTES:
        return None
    mime = _detect_magic_mime(decoded)
    return (mime, decoded) if mime is not None else None


def _opt_int(data: dict[str, Any], *keys: str) -> int | None:
    """Return the first non-None key in data parsed as int."""
    for key in keys:
        if data.get(key) is not None:
            return int(data[key])
    return None


def _opt_str(data: dict[str, Any], *keys: str) -> str | None:
    """Return the first non-None key in data parsed as str."""
    for key in keys:
        if data.get(key) is not None:
            return str(data[key])
    return None


def sanitize_calculation_method(raw: str | None) -> str:
    """Normalize a calculation method name or legacy alias to a valid v1 enum."""
    if not raw or not raw.strip():
        return "Mwl2007"
    trimmed = raw.strip()
    lower = trimmed.lower()
    if lower == "unity2023":
        return "UnityThirdNight"
    if lower == "ditib2023":
        return "Diyanet"
    if lower in _LEGACY_IHTIYAT_ALIASES:
        return "Ihtiyat"
    for method in CALCULATION_METHODS:
        if method.lower() == lower:
            return method
    return "Mwl2007"


def extract_mosque_identifier(raw: str) -> str:
    """Extract a mosque slug, UUID, or TV code from user input or a waqti.app URL."""
    cleaned = raw.strip()
    if not cleaned:
        raise WaqtiValidationError("Mosque identifier cannot be empty.")

    if "://" in cleaned:
        parsed = urlparse(cleaned)
        parts = [part for part in parsed.path.split("/") if part]
        if "mosques" in parts:
            idx = parts.index("mosques")
            if idx + 1 < len(parts):
                return parts[idx + 1].strip()
        if parts:
            return parts[-1].strip()

    cleaned = cleaned.split("?")[0].split("#")[0].rstrip("/")
    if "/mosques/" in cleaned:
        cleaned = cleaned.split("/mosques/")[-1].split("/")[0]
    elif "/" in cleaned:
        cleaned = cleaned.rsplit("/", maxsplit=1)[-1]

    if not cleaned:
        raise WaqtiValidationError("Could not extract a mosque slug or ID from the input.")
    return cleaned


def parse_iso_duration_seconds(raw: str | int | float | None) -> float:
    """Parse an ISO-8601 duration string (e.g. PT13H44M24S) or number into seconds."""
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    match = _ISO_DURATION_RE.match(raw.strip())
    if not match:
        return 0.0
    days = float(match.group("days") or 0)
    hours = float(match.group("hours") or 0)
    minutes = float(match.group("minutes") or 0)
    seconds = float(match.group("seconds") or 0)
    return days * 86400.0 + hours * 3600.0 + minutes * 60.0 + seconds


def parse_hhmm(raw: str | None) -> dt_time | None:
    """Parse an HH:MM or HH:MM:SS string into a naive time object."""
    if not raw:
        return None
    match = _HHMM_RE.match(raw.strip())
    if not match:
        return None
    return dt_time(
        hour=int(match.group(1)),
        minute=int(match.group(2)),
        second=int(match.group(3) or 0),
    )


def _parse_instant(value: Any) -> datetime:
    """Parse an ISO-8601 UTC timestamp string or epochSeconds dict to UTC datetime."""
    if isinstance(value, str):
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = f"{normalized[:-1]}+00:00"
        dt = datetime.fromisoformat(normalized)
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    if isinstance(value, dict) and "epochSeconds" in value:
        sec = int(value["epochSeconds"])
        nsec = int(value.get("nanosecondsOfSecond", 0))
        return datetime.fromtimestamp(sec + nsec / 1_000_000_000.0, tz=UTC)
    raise WaqtiValidationError(f"Unsupported instant format: {value!r}")


def _parse_local_str(value: Any) -> str:
    """Parse local datetime string or nested LocalDateTime payload."""
    if isinstance(value, str):
        return value
    val = value.get("value") if isinstance(value, dict) else None
    if isinstance(val, str):
        return val
    return str(value or "")


def _parse_local_date(value: Any) -> dt_date:
    """Parse date string or nested LocalDate payload."""
    if isinstance(value, str):
        return dt_date.fromisoformat(value)
    if isinstance(value, dict) and isinstance(value.get("value"), str):
        return dt_date.fromisoformat(value["value"])
    raise WaqtiValidationError(f"Unsupported date format: {value!r}")


def _parse_timezone_id(value: Any) -> str:
    """Parse timezone string or nested TimeZone payload."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        tz_id = value.get("id")
        if isinstance(tz_id, str):
            return tz_id
        zone_id = value.get("zoneId")
        if isinstance(zone_id, dict):
            nested_id = zone_id.get("id")
            if isinstance(nested_id, str):
                return nested_id
    return "UTC"


@dataclass(slots=True, frozen=True)
class ZonedEventTime:
    """Single prayer or astronomical event timestamp from the Waqti Prayer API."""

    local: str
    instant: datetime
    raw_instant: datetime
    offset: str
    validity: str = "Valid"
    security: float = 0.0
    adjustment: int = 0
    alternative: bool = False
    transition: bool = False
    solar_elevation: float | None = None
    solar_azimuth: float | None = None

    @property
    def is_valid(self) -> bool:
        """Return True unless high-latitude calculation failed without fallback."""
        return self.validity.lower() != "invalid"

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> ZonedEventTime:
        """Create a ZonedEventTime from a JSON object."""
        instant = _parse_instant(data["instant"])
        raw_instant_val = data.get("rawInstant")
        raw_instant = _parse_instant(raw_instant_val) if raw_instant_val else instant
        solar = data.get("solarPosition")
        elevation = (
            float(solar["elevation"]) if isinstance(solar, dict) and "elevation" in solar else None
        )
        azimuth = (
            float(solar["azimuth"]) if isinstance(solar, dict) and "azimuth" in solar else None
        )
        return cls(
            local=_parse_local_str(data.get("local")),
            instant=instant,
            raw_instant=raw_instant,
            offset=str(data.get("offset", "+00:00")),
            validity=str(data.get("validity", "Valid")),
            security=float(data.get("security", 0.0)),
            adjustment=int(data.get("adjustment", 0)),
            alternative=bool(data.get("alternative", False)),
            transition=bool(data.get("transition", False)),
            solar_elevation=elevation,
            solar_azimuth=azimuth,
        )


@dataclass(slots=True, frozen=True)
class HijriDate:
    """Hijri calendar date returned by the Waqti API."""

    year: int
    month: int
    day: int

    @property
    def month_name_en(self) -> str:
        """Return transliterated English Hijri month name."""
        return HIJRI_MONTHS_EN.get(self.month, f"Month {self.month}")

    @property
    def month_name_ar(self) -> str:
        """Return Arabic Hijri month name."""
        return HIJRI_MONTHS_AR.get(self.month, str(self.month))

    @property
    def formatted_en(self) -> str:
        """Return human-readable Hijri date string."""
        return f"{self.day} {self.month_name_en} {self.year} AH"

    @property
    def iso_str(self) -> str:
        """Return YYYY-MM-DD formatted Hijri date string."""
        return f"{self.year:04d}-{self.month:02d}-{self.day:02d}"

    @property
    def is_ramadan(self) -> bool:
        """Return True if this Hijri date falls in Ramadan (month 9)."""
        return self.month == 9

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> HijriDate:
        """Construct a HijriDate from API JSON."""
        return cls(
            year=int(data["year"]),
            month=int(data["month"]),
            day=int(data["day"]),
        )


@dataclass(slots=True, frozen=True)
class DailyPrayerTimes:
    """Complete single-day prayer schedule returned by /v1/prayer/times."""

    date: dt_date
    timezone: str
    hijri_date: HijriDate
    hijri_date_after_maghrib: HijriDate
    night_length_seconds: float
    sunshine_seconds: float
    fasting_seconds: float
    sleeping_seconds: float
    fajr: ZonedEventTime
    fajr_certain: ZonedEventTime
    shuruk: ZonedEventTime
    duha: ZonedEventTime
    istiwa: ZonedEventTime
    dhuhr: ZonedEventTime
    asr: ZonedEventTime
    asr_two_shadow_length: ZonedEventTime
    asr_end: ZonedEventTime
    maghrib: ZonedEventTime
    ishaa: ZonedEventTime
    end_ishaa: ZonedEventTime
    first_third_night: ZonedEventTime
    half_night: ZonedEventTime
    third_night: ZonedEventTime
    first_third_shuruk: ZonedEventTime
    day_break: ZonedEventTime
    method: str
    asr_method: str
    fajr_mode: str
    combine_ishaa: bool
    maghrib_elevation_offset_seconds: int
    raw_payload: dict[str, Any] = field(repr=False)

    @property
    def has_invalid_core_times(self) -> bool:
        """Return True if any core prayer slot carries validity == 'Invalid'."""
        return any(
            not slot.is_valid
            for slot in (
                self.fajr,
                self.shuruk,
                self.dhuhr,
                self.asr,
                self.maghrib,
                self.ishaa,
            )
        )

    def get_slot(self, slot: str) -> ZonedEventTime | None:
        """Return a ZonedEventTime by canonical slot key."""
        slot_map: dict[str, ZonedEventTime] = {
            "fajr": self.fajr,
            "fajr_certain": self.fajr_certain,
            "shuruk": self.shuruk,
            "duha": self.duha,
            "istiwa": self.istiwa,
            "dhuhr": self.dhuhr,
            "asr": self.asr,
            "asr_two_shadow": self.asr_two_shadow_length,
            "asr_end": self.asr_end,
            "maghrib": self.maghrib,
            "ishaa": self.ishaa,
            "end_ishaa": self.end_ishaa,
            "first_third_night": self.first_third_night,
            "half_night": self.half_night,
            "third_night": self.third_night,
            "first_third_shuruk": self.first_third_shuruk,
            "day_break": self.day_break,
        }
        return slot_map.get(slot)

    def to_storage_dict(self) -> dict[str, Any]:
        """Return the lossless API JSON dictionary for persistent caching."""
        return dict(self.raw_payload)

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> DailyPrayerTimes:
        """Parse a DailyPrayerTimes from a /v1/prayer/times JSON object."""
        try:
            asr_selected = data.get("asrSelected")
            asr_primary = asr_selected if isinstance(asr_selected, dict) else data["asr"]
            return cls(
                date=_parse_local_date(data["date"]),
                timezone=_parse_timezone_id(data.get("timezone")),
                hijri_date=HijriDate.from_api_dict(data["hijriDate"]),
                hijri_date_after_maghrib=HijriDate.from_api_dict(data["hijriDateAfterMaghrib"]),
                night_length_seconds=parse_iso_duration_seconds(data.get("nightLength")),
                sunshine_seconds=parse_iso_duration_seconds(data.get("sunshine")),
                fasting_seconds=parse_iso_duration_seconds(data.get("fasting")),
                sleeping_seconds=parse_iso_duration_seconds(data.get("sleeping")),
                fajr=ZonedEventTime.from_api_dict(data["fajr"]),
                fajr_certain=ZonedEventTime.from_api_dict(data["fajrCertain"]),
                shuruk=ZonedEventTime.from_api_dict(data["shuruk"]),
                duha=ZonedEventTime.from_api_dict(data["duha"]),
                istiwa=ZonedEventTime.from_api_dict(data["istiwa"]),
                dhuhr=ZonedEventTime.from_api_dict(data["dhuhr"]),
                asr=ZonedEventTime.from_api_dict(asr_primary),
                asr_two_shadow_length=ZonedEventTime.from_api_dict(data["asrTwoShadowLength"]),
                asr_end=ZonedEventTime.from_api_dict(data["asrEnd"]),
                maghrib=ZonedEventTime.from_api_dict(data["maghrib"]),
                ishaa=ZonedEventTime.from_api_dict(data["ishaa"]),
                end_ishaa=ZonedEventTime.from_api_dict(data["endIshaa"]),
                first_third_night=ZonedEventTime.from_api_dict(data["firstThirdNight"]),
                half_night=ZonedEventTime.from_api_dict(data["halfNight"]),
                third_night=ZonedEventTime.from_api_dict(data["thirdNight"]),
                first_third_shuruk=ZonedEventTime.from_api_dict(data["firstThirdShuruk"]),
                day_break=ZonedEventTime.from_api_dict(data["dayBreak"]),
                method=str(data.get("method", "Mwl2007")),
                asr_method=str(data.get("asrMethod", "OneShadowLength")),
                fajr_mode=str(data.get("fajrMode", "Standard")),
                combine_ishaa=bool(data.get("combineIshaa", False)),
                maghrib_elevation_offset_seconds=int(data.get("maghribElevationOffsetSeconds", 0)),
                raw_payload=dict(data),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise WaqtiValidationError(f"Invalid PrayerTimes payload: {err}") from err


@dataclass(slots=True, frozen=True)
class IqamahRule:
    """Iqamah calculation rule for a single daily prayer slot."""

    mode: str = "offset"
    offset_minutes: int | None = None
    fixed_time: str | None = None
    round_step_minutes: int | None = None
    min_buffer_minutes: int | None = None
    ramadan_offset_minutes: int | None = None

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> IqamahRule:
        """Create an IqamahRule from JSON (accepting camelCase or snake_case keys)."""
        return cls(
            mode=str(data.get("mode", "offset")).strip().lower(),
            offset_minutes=_opt_int(data, "offsetMinutes", "offset_minutes"),
            fixed_time=_opt_str(data, "fixedTime", "fixed_time"),
            round_step_minutes=_opt_int(data, "roundStepMinutes", "round_step_minutes"),
            min_buffer_minutes=_opt_int(data, "minBufferMinutes", "min_buffer_minutes"),
            ramadan_offset_minutes=_opt_int(data, "ramadanOffsetMinutes", "ramadan_offset_minutes"),
        )


@dataclass(slots=True, frozen=True)
class JumuahSlot:
    """Friday Jumu'ah congregation shift timing."""

    id: str
    label: str
    khutbah_time: str
    iqamah_time: str
    languages: tuple[str, ...] = ()
    imam_or_note: str | None = None

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> JumuahSlot:
        """Create a JumuahSlot from JSON."""
        return cls(
            id=str(data.get("id", "jumuah-1")),
            label=str(data.get("label", "Jumu'ah")),
            khutbah_time=_opt_str(data, "khutbahTime", "khutbah_time") or "13:00",
            iqamah_time=_opt_str(data, "iqamahTime", "iqamah_time") or "13:30",
            languages=tuple(str(lang) for lang in data.get("languages") or ()),
            imam_or_note=_opt_str(data, "imamOrNote", "imam_or_note"),
        )


@dataclass(slots=True, frozen=True)
class EidPrayerSlot:
    """Eid prayer schedule entry."""

    id: str
    eid_type: str
    label: str
    takbirat_time: str | None
    salah_time: str
    date_iso: str | None = None
    languages: tuple[str, ...] = ()
    note: str | None = None

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> EidPrayerSlot:
        """Create an EidPrayerSlot from JSON."""
        raw_note = data.get("note")
        return cls(
            id=str(data.get("id", "eid-1")),
            eid_type=str(data.get("type", "fitr")),
            label=str(data.get("label", "Eid Prayer")),
            takbirat_time=data.get("takbiratTime"),
            salah_time=str(data.get("salahTime", "08:00")),
            date_iso=data.get("dateIso"),
            languages=tuple(str(lang) for lang in data.get("languages") or ()),
            note=str(raw_note).strip() or None if raw_note is not None else None,
        )


@dataclass(slots=True, frozen=True)
class MosqueAnnouncement:
    """Public announcement / flash message configured in Waqti Mosque Studio."""

    id: str
    title: str
    body: str
    pinned: bool = False
    urgent: bool = False
    category: str | None = None
    starts_at_iso: str | None = None
    expires_at_iso: str | None = None

    def is_active_on(self, target_date: dt_date) -> bool:
        """Return True when the announcement is active on target_date."""
        if self.starts_at_iso:
            try:
                if target_date < dt_date.fromisoformat(self.starts_at_iso[:10]):
                    return False
            except ValueError:
                pass
        if self.expires_at_iso:
            try:
                if target_date > dt_date.fromisoformat(self.expires_at_iso[:10]):
                    return False
            except ValueError:
                pass
        return bool(self.title or self.body)

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> MosqueAnnouncement:
        """Create a MosqueAnnouncement from JSON."""
        raw_cat = data.get("category")
        raw_start = data.get("startsAtIso")
        raw_end = data.get("expiresAtIso")
        return cls(
            id=str(data.get("id") or "ann"),
            title=str(data.get("title") or "").strip(),
            body=str(data.get("body") or "").strip(),
            pinned=bool(data.get("pinned", False)),
            urgent=bool(data.get("urgent", False)),
            category=str(raw_cat).strip() or None if raw_cat is not None else None,
            starts_at_iso=str(raw_start).strip() or None if raw_start is not None else None,
            expires_at_iso=str(raw_end).strip() or None if raw_end is not None else None,
        )


@dataclass(slots=True, frozen=True)
class MosqueKhutbahDetails:
    """Friday Khutbah topic and khatib details from Waqti Mosque Studio."""

    khatib_name: str | None = None
    topic: str | None = None
    date_iso: str | None = None
    notes: str | None = None

    @classmethod
    def from_api_dict(cls, data: dict[str, Any] | None) -> MosqueKhutbahDetails | None:
        """Construct MosqueKhutbahDetails when at least one field is populated."""
        if not isinstance(data, dict):
            return None
        khatib = str(data.get("khatibName") or "").strip() or None
        topic = str(data.get("topic") or "").strip() or None
        date_iso = str(data.get("dateIso") or "").strip() or None
        notes = str(data.get("notes") or "").strip() or None
        if khatib is None and topic is None and notes is None and date_iso is None:
            return None
        return cls(khatib_name=khatib, topic=topic, date_iso=date_iso, notes=notes)


@dataclass(slots=True, frozen=True)
class DailyTableOverride:
    """Per-date manual Adhan/Iqamah overrides configured in Waqti Mosque Studio."""

    fajr: str | None = None
    fajr_iqamah: str | None = None
    shuruk: str | None = None
    dhuhr: str | None = None
    dhuhr_iqamah: str | None = None
    asr: str | None = None
    asr_iqamah: str | None = None
    maghrib: str | None = None
    maghrib_iqamah: str | None = None
    ishaa: str | None = None
    ishaa_iqamah: str | None = None
    note: str | None = None

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> DailyTableOverride:
        """Create a DailyTableOverride from JSON."""
        return cls(
            fajr=data.get("fajr"),
            fajr_iqamah=data.get("fajrIqamah"),
            shuruk=data.get("shuruk"),
            dhuhr=data.get("dhuhr"),
            dhuhr_iqamah=data.get("dhuhrIqamah"),
            asr=data.get("asr"),
            asr_iqamah=data.get("asrIqamah"),
            maghrib=data.get("maghrib"),
            maghrib_iqamah=data.get("maghribIqamah"),
            ishaa=data.get("ishaa"),
            ishaa_iqamah=data.get("ishaaIqamah"),
            note=data.get("note"),
        )


@dataclass(slots=True, frozen=True)
class MosqueSearchHit:
    """Lightweight mosque search item returned by /api/v1/mosques?format=sync."""

    slug: str
    name: str
    city: str | None
    country_code: str
    latitude: float
    longitude: float
    elevation_meters: float
    timezone: str
    base_method: str
    overrides: dict[str, Any]
    updated_at_epoch_seconds: int

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> MosqueSearchHit:
        """Create a MosqueSearchHit from a mosque search JSON object."""
        return cls(
            slug=str(data["id"]),
            name=str(data["name"]),
            city=data.get("city"),
            country_code=str(data.get("countryCode", "")),
            latitude=float(data.get("latitude") or 0.0),
            longitude=float(data.get("longitude") or 0.0),
            elevation_meters=float(data.get("elevationMeters") or 0.0),
            timezone=str(data.get("timezone") or "UTC"),
            base_method=sanitize_calculation_method(data.get("baseMethod")),
            overrides=dict(data.get("overrides") or {}),
            updated_at_epoch_seconds=int(data.get("updatedAtEpochSeconds") or 0),
        )


@dataclass(slots=True, frozen=True)
class MosqueProfile:
    """Public mosque schedule and calculation configuration from mosques.waqti.app."""

    id: str
    slug: str
    tv_code: int | None
    name: str
    official_name: str | None
    city: str | None
    country_code: str
    latitude: float
    longitude: float
    elevation_meters: float
    timezone: str
    bound_nw_lat: float | None
    bound_nw_lon: float | None
    bound_se_lat: float | None
    bound_se_lon: float | None
    bounding_distance_km: float | None
    base_method: str
    overrides: dict[str, Any]
    iqamah: dict[str, IqamahRule]
    jumuah_slots: tuple[JumuahSlot, ...]
    taraweeh_time: str | None
    eid_prayers: tuple[EidPrayerSlot, ...]
    daily_overrides: dict[str, DailyTableOverride]
    silence_duration_minutes: int
    pre_iqamah_countdown_seconds: int
    updated_at_epoch_seconds: int
    is_verified: bool
    is_claimed: bool
    arabic_name: str | None = None
    umbrella_organization: str | None = None
    website: str | None = None
    donation_url: str | None = None
    women_area: str = "unknown"
    facilities: tuple[str, ...] = ()
    announcements: tuple[MosqueAnnouncement, ...] = ()
    khutbah: MosqueKhutbahDetails | None = None
    qiyam_time: str | None = None
    imsak_offset_minutes: int = 10
    zakat_al_fitr_note: str | None = None
    fidyah_note: str | None = None
    logo_data_uri: str | None = None
    primary_color_hex: str | None = None
    accent_color_hex: str | None = None
    audio_chime_mode: str = "off"
    raw_payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def has_custom_bounds(self) -> bool:
        """Return True if the mosque defines a city bounding box or radius override."""
        has_box = (
            self.bound_nw_lat is not None
            and self.bound_nw_lon is not None
            and self.bound_se_lat is not None
            and self.bound_se_lon is not None
        )
        return has_box or self.bounding_distance_km is not None

    def to_storage_dict(self) -> dict[str, Any]:
        """Return sanitized schedule/location dictionary for persistent caching."""
        return dict(self.raw_payload)

    @classmethod
    def from_api_dict(cls, data: dict[str, Any]) -> MosqueProfile:
        """Parse a public mosque profile JSON response, keeping schedule and display fields."""
        try:
            schedule_design = data.get("scheduleDesign") or {}
            raw_iqamah = schedule_design.get("iqamah") or {}
            iqamah_map = {
                str(slot).strip().lower(): IqamahRule.from_api_dict(rule)
                for slot, rule in raw_iqamah.items()
                if isinstance(rule, dict)
            }
            raw_jumuah = schedule_design.get("jumuahSlots") or []
            jumuah_slots = tuple(
                JumuahSlot.from_api_dict(item) for item in raw_jumuah if isinstance(item, dict)
            )
            raw_eid = schedule_design.get("eidPrayers") or []
            eid_slots = tuple(
                EidPrayerSlot.from_api_dict(item) for item in raw_eid if isinstance(item, dict)
            )
            raw_daily = schedule_design.get("dailyOverrides") or {}
            daily_overrides = {
                str(day_key): DailyTableOverride.from_api_dict(val)
                for day_key, val in raw_daily.items()
                if isinstance(val, dict)
            }
            raw_announcements = schedule_design.get("announcements") or []
            announcements = tuple(
                MosqueAnnouncement.from_api_dict(item)
                for item in raw_announcements
                if isinstance(item, dict)
            )
            raw_khutbah = schedule_design.get("khutbah")
            khutbah = MosqueKhutbahDetails.from_api_dict(raw_khutbah)
            raw_facilities = schedule_design.get("facilities") or []
            facilities = tuple(str(fac).strip() for fac in raw_facilities if str(fac).strip())
            display_settings = schedule_design.get("displaySettings") or {}
            print_settings = schedule_design.get("printSettings") or {}
            if not isinstance(print_settings, dict):
                print_settings = {}
            taraweeh = (schedule_design.get("taraweehTime") or "").strip() or None
            qiyam_time = str(print_settings.get("qiyamTime") or "").strip() or None
            raw_imsak_offset = print_settings.get("imsakOffsetMinutes")
            imsak_offset_minutes = (
                max(0, min(60, int(raw_imsak_offset))) if raw_imsak_offset is not None else 10
            )
            zakat_al_fitr_note = str(print_settings.get("zakatAlFitrNote") or "").strip() or None
            fidyah_note = str(print_settings.get("fidyahNote") or "").strip() or None
            raw_logo = print_settings.get("logoBase64")
            logo_data_uri = (
                str(raw_logo).strip()
                if decode_logo_data_uri(raw_logo) is not None and raw_logo is not None
                else None
            )
            primary_color_hex = str(print_settings.get("primaryColorHex") or "").strip() or None
            accent_color_hex = str(print_settings.get("accentColorHex") or "").strip() or None
            audio_chime_mode = str(display_settings.get("audioChimeMode") or "off").strip().lower()

            arabic_name = str(data.get("arabicName") or "").strip() or None
            umbrella_organization = str(data.get("umbrellaOrganization") or "").strip() or None
            website = str(data.get("website") or "").strip() or None
            donation_url = str(data.get("donationUrl") or "").strip() or None
            women_area = str(data.get("womenArea") or "UNKNOWN").strip().lower()

            sanitized_print: dict[str, Any] = {
                "imsakOffsetMinutes": imsak_offset_minutes,
                "qiyamTime": qiyam_time,
                "zakatAlFitrNote": zakat_al_fitr_note,
                "fidyahNote": fidyah_note,
                "primaryColorHex": primary_color_hex,
                "accentColorHex": accent_color_hex,
                "logoBase64": logo_data_uri,
            }

            sanitized_payload: dict[str, Any] = {
                "id": str(data["id"]),
                "slug": str(data["slug"]),
                "tvCode": data.get("tvCode"),
                "name": str(data["name"]),
                "officialName": data.get("officialName"),
                "arabicName": arabic_name,
                "umbrellaOrganization": umbrella_organization,
                "website": website,
                "donationUrl": donation_url,
                "womenArea": women_area,
                "city": data.get("city"),
                "countryCode": str(data.get("countryCode", "")),
                "latitude": float(data["latitude"]),
                "longitude": float(data["longitude"]),
                "elevationMeters": float(data.get("elevationMeters", 0.0)),
                "timezone": str(data["timezone"]),
                "boundNorthWestLat": data.get("boundNorthWestLat"),
                "boundNorthWestLon": data.get("boundNorthWestLon"),
                "boundSouthEastLat": data.get("boundSouthEastLat"),
                "boundSouthEastLon": data.get("boundSouthEastLon"),
                "boundingDistanceKm": data.get("boundingDistanceKm"),
                "baseMethod": sanitize_calculation_method(data.get("baseMethod")),
                "overrides": dict(data.get("overrides") or {}),
                "scheduleDesign": {
                    "iqamah": raw_iqamah,
                    "jumuahSlots": raw_jumuah,
                    "taraweehTime": taraweeh,
                    "eidPrayers": raw_eid,
                    "dailyOverrides": raw_daily,
                    "facilities": list(facilities),
                    "announcements": raw_announcements,
                    "khutbah": raw_khutbah if isinstance(raw_khutbah, dict) else None,
                    "printSettings": sanitized_print,
                    "displaySettings": {
                        "silenceDurationMinutes": int(
                            display_settings.get("silenceDurationMinutes", 12)
                        ),
                        "preIqamahCountdownSeconds": int(
                            display_settings.get("preIqamahCountdownSeconds", 90)
                        ),
                        "audioChimeMode": audio_chime_mode,
                    },
                },
                "updatedAtEpochSeconds": int(data.get("updatedAtEpochSeconds", 0)),
                "isVerified": bool(data.get("isVerified", False)),
                "isClaimed": bool(data.get("isClaimed", False)),
            }

            return cls(
                id=sanitized_payload["id"],
                slug=sanitized_payload["slug"],
                tv_code=(
                    int(sanitized_payload["tvCode"])
                    if sanitized_payload["tvCode"] is not None
                    else None
                ),
                name=sanitized_payload["name"],
                official_name=sanitized_payload["officialName"],
                city=sanitized_payload["city"],
                country_code=sanitized_payload["countryCode"],
                latitude=sanitized_payload["latitude"],
                longitude=sanitized_payload["longitude"],
                elevation_meters=sanitized_payload["elevationMeters"],
                timezone=sanitized_payload["timezone"],
                bound_nw_lat=(
                    float(data["boundNorthWestLat"])
                    if data.get("boundNorthWestLat") is not None
                    else None
                ),
                bound_nw_lon=(
                    float(data["boundNorthWestLon"])
                    if data.get("boundNorthWestLon") is not None
                    else None
                ),
                bound_se_lat=(
                    float(data["boundSouthEastLat"])
                    if data.get("boundSouthEastLat") is not None
                    else None
                ),
                bound_se_lon=(
                    float(data["boundSouthEastLon"])
                    if data.get("boundSouthEastLon") is not None
                    else None
                ),
                bounding_distance_km=(
                    float(data["boundingDistanceKm"])
                    if data.get("boundingDistanceKm") is not None
                    else None
                ),
                base_method=sanitized_payload["baseMethod"],
                overrides=sanitized_payload["overrides"],
                iqamah=iqamah_map,
                jumuah_slots=jumuah_slots,
                taraweeh_time=taraweeh,
                eid_prayers=eid_slots,
                daily_overrides=daily_overrides,
                silence_duration_minutes=int(display_settings.get("silenceDurationMinutes", 12)),
                pre_iqamah_countdown_seconds=int(
                    display_settings.get("preIqamahCountdownSeconds", 90)
                ),
                updated_at_epoch_seconds=sanitized_payload["updatedAtEpochSeconds"],
                is_verified=sanitized_payload["isVerified"],
                is_claimed=sanitized_payload["isClaimed"],
                arabic_name=arabic_name,
                umbrella_organization=umbrella_organization,
                website=website,
                donation_url=donation_url,
                women_area=women_area,
                facilities=facilities,
                announcements=announcements,
                khutbah=khutbah,
                qiyam_time=qiyam_time,
                imsak_offset_minutes=imsak_offset_minutes,
                zakat_al_fitr_note=zakat_al_fitr_note,
                fidyah_note=fidyah_note,
                logo_data_uri=logo_data_uri,
                primary_color_hex=primary_color_hex,
                accent_color_hex=accent_color_hex,
                audio_chime_mode=audio_chime_mode,
                raw_payload=sanitized_payload,
            )
        except (KeyError, TypeError, ValueError) as err:
            raise WaqtiValidationError(f"Invalid MosqueProfile payload: {err}") from err


def __getattr__(name: str) -> Any:
    """Lazily re-export moved timing/Iqamah helpers for backwards compatibility."""
    if name in {"apply_daily_override", "compute_iqamah_datetime", "local_hhmm_to_utc"}:
        from . import iqamah

        return getattr(iqamah, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
