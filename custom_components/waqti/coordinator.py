"""Coordinator and persistent monthly cache manager for Waqti."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
from datetime import date as dt_date
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    DailyPrayerTimes,
    MosqueProfile,
    WaqtiApiClient,
    WaqtiConnectionError,
    WaqtiError,
    WaqtiNotFoundError,
    WaqtiRateLimitError,
    sanitize_calculation_method,
)
from .const import (
    CONF_ASR_METHOD,
    CONF_ELEVATION,
    CONF_FAJR_MODE,
    CONF_METHOD,
    CONF_MODE,
    CONF_MOSQUE_SLUG,
    CONF_OVERRIDES,
    CONF_TIMEZONE,
    DEFAULT_ASR_METHOD,
    DEFAULT_FAJR_MODE,
    DEFAULT_METHOD,
    DOMAIN,
    ISSUE_MOSQUE_NOT_FOUND,
    ISSUE_POLAR_INVALID_TIMES,
    MODE_MOSQUE_SYNC,
    STORAGE_VERSION,
    WAQTI_HOME_URL,
)
from .models import (
    ResolvedEidPrayer,
    ResolvedJumuahShift,
    WaqtiComputedState,
    WaqtiCoordinatorData,
    WaqtiScheduledEvent,
    month_key,
    next_month,
    prev_month,
    resolve_taraweeh_datetime,
    resolve_zoneinfo,
)
from .schedule_engine import WaqtiScheduleEngine

__all__ = [
    "ResolvedEidPrayer",
    "ResolvedJumuahShift",
    "WaqtiComputedState",
    "WaqtiCoordinatorData",
    "WaqtiDataUpdateCoordinator",
    "WaqtiScheduleEngine",
    "WaqtiScheduledEvent",
    "build_config_signature",
    "build_manual_overrides",
    "resolve_taraweeh_datetime",
    "resolve_zoneinfo",
]

_LOGGER = logging.getLogger(__name__)


def build_manual_overrides(entry: ConfigEntry) -> dict[str, Any]:
    """Merge manual entry data and options overrides into CalculationOverrides JSON."""
    data = entry.data
    options = entry.options
    merged: dict[str, Any] = dict(options.get(CONF_OVERRIDES) or {})

    merged["asrMethod"] = (
        options.get(CONF_ASR_METHOD) or data.get(CONF_ASR_METHOD) or DEFAULT_ASR_METHOD
    )
    merged["fajrMode"] = (
        options.get(CONF_FAJR_MODE) or data.get(CONF_FAJR_MODE) or DEFAULT_FAJR_MODE
    )
    return {k: v for k, v in merged.items() if v is not None}


def build_config_signature(entry: ConfigEntry, mosque: MosqueProfile | None = None) -> str:
    """Create a deterministic cache invalidation signature for an entry."""
    mode = entry.data.get(CONF_MODE)
    if mode == MODE_MOSQUE_SYNC and mosque is not None:
        payload: dict[str, Any] = {
            "mode": mode,
            "slug": mosque.slug,
            "lat": round(mosque.latitude, 6),
            "lon": round(mosque.longitude, 6),
            "elev": round(mosque.elevation_meters, 2),
            "tz": mosque.timezone,
            "method": mosque.base_method,
            "overrides": mosque.overrides,
            "bounds": (
                mosque.bound_nw_lat,
                mosque.bound_nw_lon,
                mosque.bound_se_lat,
                mosque.bound_se_lon,
                mosque.bounding_distance_km,
            ),
        }
    else:
        payload = {
            "mode": mode,
            "slug": entry.data.get(CONF_MOSQUE_SLUG),
            "lat": round(float(entry.data.get(CONF_LATITUDE, 0.0)), 6),
            "lon": round(float(entry.data.get(CONF_LONGITUDE, 0.0)), 6),
            "elev": round(float(entry.data.get(CONF_ELEVATION, 0.0)), 2),
            "tz": str(entry.data.get(CONF_TIMEZONE, "UTC")),
            "method": sanitize_calculation_method(
                entry.options.get(CONF_METHOD) or entry.data.get(CONF_METHOD) or DEFAULT_METHOD
            ),
            "overrides": build_manual_overrides(entry),
        }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _parse_cached_months(raw_months: Any) -> dict[str, dict[str, DailyPrayerTimes]]:
    """Deserialize persisted monthly prayer schedules, skipping corrupt entries."""
    if not isinstance(raw_months, dict):
        return {}
    loaded: dict[str, dict[str, DailyPrayerTimes]] = {}
    for m_key, days_dict in raw_months.items():
        if not isinstance(days_dict, dict):
            continue
        parsed_days: dict[str, DailyPrayerTimes] = {}
        for date_key, raw_day in days_dict.items():
            if not isinstance(raw_day, dict):
                continue
            try:
                parsed_days[str(date_key)] = DailyPrayerTimes.from_api_dict(raw_day)
            except WaqtiError:
                continue
        if parsed_days:
            loaded[str(m_key)] = parsed_days
    return loaded


def _determine_required_months(now_local: datetime) -> list[tuple[int, int, bool]]:
    """Return [(year, month, is_critical)] months required for reliable transition handling."""
    today_date = now_local.date()
    tomorrow_date = today_date + timedelta(days=1)
    yesterday_date = today_date - timedelta(days=1)

    required: list[tuple[int, int, bool]] = [(today_date.year, today_date.month, True)]
    if (tomorrow_date.year, tomorrow_date.month) != (today_date.year, today_date.month):
        required.append((tomorrow_date.year, tomorrow_date.month, False))
    elif today_date.day >= 25:
        ny, nm = next_month(today_date.year, today_date.month)
        required.append((ny, nm, False))

    if now_local.hour < 6 and (yesterday_date.year, yesterday_date.month) != (
        today_date.year,
        today_date.month,
    ):
        required.append((yesterday_date.year, yesterday_date.month, False))
    return required


class WaqtiDataUpdateCoordinator(DataUpdateCoordinator[WaqtiCoordinatorData]):
    """Coordinator managing monthly schedule caching and Mosque Network Sync."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: WaqtiApiClient,
    ) -> None:
        self.client = client
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}.{entry.entry_id}",
        )
        self._months_cache: dict[str, dict[str, DailyPrayerTimes]] = {}
        self._mosque_profile: MosqueProfile | None = None
        self._config_signature: str = ""
        self._cache_lock = asyncio.Lock()
        self._offline_logged: bool = False
        self.last_manual_refresh_monotonic: float | None = None

        mode = entry.data.get(CONF_MODE)
        jitter = random.randint(0, 1800) if mode == MODE_MOSQUE_SYNC else 0
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(hours=12, seconds=jitter),
        )

    @property
    def mode(self) -> str:
        """Return entry operating mode."""
        return str(self.config_entry.data.get(CONF_MODE, "manual"))

    @property
    def timezone_id(self) -> str:
        """Return active IANA timezone string."""
        if self.mode == MODE_MOSQUE_SYNC and self._mosque_profile is not None:
            return self._mosque_profile.timezone
        return str(self.config_entry.data.get(CONF_TIMEZONE) or self.hass.config.time_zone)

    @property
    def coordinates(self) -> tuple[float, float]:
        """Return active (latitude, longitude) tuple."""
        if self.mode == MODE_MOSQUE_SYNC and self._mosque_profile is not None:
            return self._mosque_profile.latitude, self._mosque_profile.longitude
        return (
            float(self.config_entry.data.get(CONF_LATITUDE, self.hass.config.latitude)),
            float(self.config_entry.data.get(CONF_LONGITUDE, self.hass.config.longitude)),
        )

    def _log_connection_failure_once(self, message: str, *args: Any) -> None:
        if not self._offline_logged:
            _LOGGER.warning(message, *args)
            self._offline_logged = True

    async def async_load_cache(self) -> None:
        """Load persisted monthly prayer schedules and mosque profile from .storage."""
        try:
            stored = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Corrupt or unreadable Waqti cache for '%s', resetting: %s",
                self.config_entry.title,
                err,
            )
            self._months_cache.clear()
            self._mosque_profile = None
            self._config_signature = ""
            return
        if not isinstance(stored, dict):
            return

        self._config_signature = str(stored.get("config_signature", ""))
        raw_mosque = stored.get("mosque_profile")
        if isinstance(raw_mosque, dict):
            try:
                self._mosque_profile = MosqueProfile.from_api_dict(raw_mosque)
            except WaqtiError as err:
                _LOGGER.debug("Ignoring stale cached mosque profile: %s", err)
                self._mosque_profile = None

        self._months_cache = _parse_cached_months(stored.get("months"))

    async def _async_save_cache(self) -> None:
        """Persist cached monthly schedules and mosque profile to .storage."""
        serialized_months = {
            m_key: {date_key: day.to_storage_dict() for date_key, day in days.items()}
            for m_key, days in self._months_cache.items()
        }
        payload: dict[str, Any] = {
            "config_signature": self._config_signature,
            "mosque_profile": (
                self._mosque_profile.to_storage_dict() if self._mosque_profile is not None else None
            ),
            "months": serialized_months,
        }
        await self._store.async_save(payload)

    def _prune_old_months(self, current_year: int, current_month: int) -> bool:
        """Keep previous, current, and future months; prune anything older."""
        prev_year, prev_month_num = prev_month(current_year, current_month)
        min_key = month_key(prev_year, prev_month_num)
        stale_keys = [k for k in self._months_cache if k < min_key]
        for key in stale_keys:
            self._months_cache.pop(key, None)
        return bool(stale_keys)

    def _has_day(self, day_date: dt_date) -> bool:
        return day_date.isoformat() in self._months_cache.get(
            month_key(day_date.year, day_date.month), {}
        )

    def _resolve_api_request_params(self) -> dict[str, Any]:
        """Resolve prayer time request parameters from synced mosque or manual entry."""
        lat, lon = self.coordinates
        if self.mode == MODE_MOSQUE_SYNC and self._mosque_profile is not None:
            return {
                "latitude": lat,
                "longitude": lon,
                "timezone": self.timezone_id,
                "elevation": self._mosque_profile.elevation_meters,
                "method": self._mosque_profile.base_method,
                "overrides": self._mosque_profile.overrides or None,
                "bound_nw_lat": self._mosque_profile.bound_nw_lat,
                "bound_nw_lon": self._mosque_profile.bound_nw_lon,
                "bound_se_lat": self._mosque_profile.bound_se_lat,
                "bound_se_lon": self._mosque_profile.bound_se_lon,
                "bounding_distance_km": self._mosque_profile.bounding_distance_km,
            }
        return {
            "latitude": lat,
            "longitude": lon,
            "timezone": self.timezone_id,
            "elevation": float(self.config_entry.data.get(CONF_ELEVATION, 0.0)),
            "method": sanitize_calculation_method(
                self.config_entry.options.get(CONF_METHOD)
                or self.config_entry.data.get(CONF_METHOD)
                or DEFAULT_METHOD
            ),
            "overrides": build_manual_overrides(self.config_entry) or None,
            "bound_nw_lat": None,
            "bound_nw_lon": None,
            "bound_se_lat": None,
            "bound_se_lon": None,
            "bounding_distance_km": None,
        }

    async def async_ensure_month_cached(self, year: int, month: int) -> dict[str, DailyPrayerTimes]:
        """Return cached month schedule, fetching and persisting on demand for Calendar queries."""
        m_key = month_key(year, month)
        if cached := self._months_cache.get(m_key):
            return cached

        async with self._cache_lock:
            if cached := self._months_cache.get(m_key):
                return cached
            params = self._resolve_api_request_params()
            try:
                days = await self.client.async_get_month_times(year=year, month=month, **params)
            except WaqtiError as err:
                _LOGGER.warning("On-demand month fetch failed for %s: %s", m_key, err)
                return {}

            parsed = {d.date.isoformat(): d for d in days}
            if not parsed:
                return {}
            self._months_cache[m_key] = parsed
            await self._async_save_cache()
            if self.data is not None:
                self.data.months_cache = dict(self._months_cache)
            return parsed

    async def _async_sync_mosque_profile(self, mosque_issue_id: str) -> tuple[bool, bool]:
        """Fetch latest MosqueProfile, managing repair issues and offline cache fallback."""
        slug = str(self.config_entry.data.get(CONF_MOSQUE_SLUG, ""))
        try:
            latest = await self.client.async_get_mosque(slug)
        except WaqtiNotFoundError as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                mosque_issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key="mosque_not_found",
                translation_placeholders={"mosque": slug, "title": self.config_entry.title},
                learn_more_url=WAQTI_HOME_URL,
            )
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="mosque_not_found",
                translation_placeholders={"mosque": slug},
            ) from err
        except WaqtiRateLimitError as err:
            if self._mosque_profile is None:
                raise UpdateFailed(
                    f"Rate limited while loading mosque '{slug}': {err}",
                    retry_after=float(err.retry_after or 60),
                ) from err
            self._log_connection_failure_once(
                "Mosque sync temporarily rate-limited for '%s', using cached profile: %s",
                slug,
                err,
            )
            return False, True
        except WaqtiConnectionError as err:
            if self._mosque_profile is None:
                raise UpdateFailed(
                    f"Unable to load initial mosque profile for '{slug}': {err}"
                ) from err
            self._log_connection_failure_once(
                "Mosque sync temporarily unavailable for '%s', using cached profile: %s",
                slug,
                err,
            )
            return False, True

        ir.async_delete_issue(self.hass, DOMAIN, mosque_issue_id)
        if (
            self._mosque_profile is None
            or latest.updated_at_epoch_seconds != self._mosque_profile.updated_at_epoch_seconds
        ):
            self._mosque_profile = latest
            return True, False
        return False, False

    async def _async_fetch_missing_months(
        self, required_months: list[tuple[int, int, bool]], today_date: dt_date
    ) -> tuple[bool, bool]:
        """Populate any uncached required months, preserving offline cache on transient errors."""
        cache_dirty = False
        fallback_used = False
        api_params = self._resolve_api_request_params()

        for req_year, req_month, is_critical in required_months:
            m_key = month_key(req_year, req_month)
            if self._months_cache.get(m_key):
                continue
            try:
                async with self._cache_lock:
                    if not self._months_cache.get(m_key):
                        days = await self.client.async_get_month_times(
                            year=req_year, month=req_month, **api_params
                        )
                        self._months_cache[m_key] = {d.date.isoformat(): d for d in days}
                        cache_dirty = True
            except WaqtiRateLimitError as err:
                if is_critical and not self._has_day(today_date):
                    raise UpdateFailed(
                        f"Rate limited fetching Waqti schedule for {m_key}: {err}",
                        retry_after=float(err.retry_after or 60),
                    ) from err
                fallback_used = True
                self._log_connection_failure_once(
                    "Rate-limited fetching Waqti schedule for %s (continuing with cached data): %s",
                    m_key,
                    err,
                )
            except WaqtiError as err:
                if is_critical and not self._has_day(today_date):
                    raise UpdateFailed(
                        f"Failed fetching Waqti schedule for {m_key}: {err}"
                    ) from err
                fallback_used = True
                self._log_connection_failure_once(
                    "Failed fetching Waqti schedule for %s (continuing with cached data): %s",
                    m_key,
                    err,
                )
        return cache_dirty, fallback_used

    def _sync_polar_validity_issue(self, today_date: dt_date) -> None:
        today_obj = self._months_cache.get(month_key(today_date.year, today_date.month), {}).get(
            today_date.isoformat()
        )
        polar_issue_id = ISSUE_POLAR_INVALID_TIMES.format(entry_id=self.config_entry.entry_id)
        if today_obj is not None and today_obj.has_invalid_core_times:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                polar_issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="polar_invalid_times",
                translation_placeholders={"title": self.config_entry.title},
                learn_more_url=WAQTI_HOME_URL,
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, polar_issue_id)

    async def _async_update_data(self) -> WaqtiCoordinatorData:
        """Refresh Mosque profile (if synced) and ensure monthly prayer caches exist."""
        cache_dirty = False
        fallback_used = False
        is_mosque_sync = self.mode == MODE_MOSQUE_SYNC

        if is_mosque_sync:
            mosque_issue_id = ISSUE_MOSQUE_NOT_FOUND.format(entry_id=self.config_entry.entry_id)
            cache_dirty, fallback_used = await self._async_sync_mosque_profile(mosque_issue_id)

        new_signature = build_config_signature(
            self.config_entry,
            self._mosque_profile if is_mosque_sync else None,
        )
        if new_signature != self._config_signature:
            self._months_cache.clear()
            self._config_signature = new_signature
            cache_dirty = True

        tz = resolve_zoneinfo(self.timezone_id, self.hass.config.time_zone)
        now_local = dt_util.utcnow().astimezone(tz)
        today_date = now_local.date()

        if self._prune_old_months(today_date.year, today_date.month):
            cache_dirty = True

        months_dirty, months_fallback = await self._async_fetch_missing_months(
            _determine_required_months(now_local), today_date
        )
        cache_dirty = cache_dirty or months_dirty
        fallback_used = fallback_used or months_fallback

        if not self._has_day(today_date):
            raise UpdateFailed(f"No prayer times available for {today_date.isoformat()}")

        if not fallback_used and self._offline_logged:
            _LOGGER.info("Waqti API connection restored for '%s'", self.config_entry.title)
            self._offline_logged = False

        self._sync_polar_validity_issue(today_date)
        if cache_dirty:
            await self._async_save_cache()

        return WaqtiCoordinatorData(
            mosque_profile=self._mosque_profile,
            months_cache=dict(self._months_cache),
            last_sync_utc=dt_util.utcnow(),
            config_signature=self._config_signature,
        )
