"""Async HTTP client for api.waqti.app/v1 and mosques.waqti.app/api/v1."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import aiohttp

from .exceptions import (
    WaqtiConnectionError,
    WaqtiNotFoundError,
    WaqtiRateLimitError,
    WaqtiValidationError,
)
from .models import (
    DailyPrayerTimes,
    MosqueProfile,
    MosqueSearchHit,
    extract_mosque_identifier,
    sanitize_calculation_method,
)

DEFAULT_PRAYER_BASE_URL = "https://api.waqti.app/v1"
DEFAULT_MOSQUE_BASE_URL = "https://mosques.waqti.app/api/v1"
DEFAULT_TIMEOUT_SECONDS = 20
DEFAULT_CONNECT_TIMEOUT_SECONDS = 8
DEFAULT_READ_TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TRANSIENT_RETRY_STATUSES: frozenset[int] = frozenset({502, 503, 504})


async def _raise_for_error_status(resp: aiohttp.ClientResponse, url: str) -> None:
    """Raise a domain-specific Waqti error for non-2xx HTTP responses."""
    if resp.status == 404:
        raise WaqtiNotFoundError(f"Resource not found: {url}")
    if resp.status == 429:
        retry_header = resp.headers.get("Retry-After")
        retry_after = int(retry_header) if retry_header and retry_header.isdigit() else None
        raise WaqtiRateLimitError(
            f"Waqti API rate limit exceeded on {url}",
            retry_after=retry_after,
        )
    if resp.status in (400, 422):
        text = await resp.text()
        raise WaqtiValidationError(f"Waqti API rejected request ({resp.status}): {text[:250]}")
    if resp.status >= 500:
        raise WaqtiConnectionError(f"Waqti API server error ({resp.status}) on {url}")
    if resp.status >= 400:
        text = await resp.text()
        raise WaqtiConnectionError(f"Unexpected HTTP {resp.status} from {url}: {text[:250]}")


class WaqtiApiClient:
    """Async REST client for Waqti Prayer Times v1 and Mosque Network Sync."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        user_agent: str,
        prayer_base_url: str = DEFAULT_PRAYER_BASE_URL,
        mosque_base_url: str = DEFAULT_MOSQUE_BASE_URL,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = 1,
        retry_base_delay: float = 0.2,
    ) -> None:
        self._session = session
        self._user_agent = user_agent
        self._prayer_base_url = prayer_base_url.rstrip("/")
        self._mosque_base_url = mosque_base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(
            total=timeout_seconds,
            connect=min(DEFAULT_CONNECT_TIMEOUT_SECONDS, timeout_seconds),
            sock_read=min(DEFAULT_READ_TIMEOUT_SECONDS, timeout_seconds),
        )
        self._max_retries = max(0, max_retries)
        self._retry_base_delay = max(0.0, retry_base_delay)

    def _headers(self) -> dict[str, str]:
        return {"Accept": "application/json", "User-Agent": self._user_agent}

    def _backoff_delay(self, attempt: int) -> float:
        return self._retry_base_delay * float(1 << attempt) + random.uniform(0.0, 0.1)

    async def _read_bounded_json(self, resp: aiohttp.ClientResponse, url: str) -> Any:
        content_length = resp.content_length
        if content_length is not None and content_length > MAX_RESPONSE_BYTES:
            raise WaqtiValidationError(
                f"Response from {url} exceeds maximum {MAX_RESPONSE_BYTES} bytes"
            )
        buf = bytearray()
        async for chunk in resp.content.iter_chunked(65536):
            buf.extend(chunk)
            if len(buf) > MAX_RESPONSE_BYTES:
                raise WaqtiValidationError(
                    f"Response from {url} exceeds maximum {MAX_RESPONSE_BYTES} bytes"
                )
        try:
            return json.loads(buf.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise WaqtiValidationError(f"Invalid JSON payload from {url}: {err}") from err

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        last_error: WaqtiConnectionError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with self._session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=self._headers(),
                    timeout=self._timeout,
                ) as resp:
                    if resp.status in TRANSIENT_RETRY_STATUSES:
                        last_error = WaqtiConnectionError(
                            f"Waqti API temporary server error ({resp.status}) on {url}"
                        )
                    else:
                        await _raise_for_error_status(resp, url)
                        return await self._read_bounded_json(resp, url)
            except (TimeoutError, aiohttp.ClientError) as err:
                last_error = WaqtiConnectionError(f"Error communicating with {url}: {err}")
                if attempt >= self._max_retries:
                    raise last_error from err
            if attempt < self._max_retries:
                await asyncio.sleep(self._backoff_delay(attempt))
        raise last_error or WaqtiConnectionError(f"Request failed on {url}")

    @staticmethod
    def _clean_overrides(overrides: dict[str, Any] | None) -> dict[str, Any]:
        if not overrides:
            return {}
        return {k: v for k, v in overrides.items() if v is not None}

    @staticmethod
    def _build_prayer_payload(
        *,
        latitude: float,
        longitude: float,
        elevation: float,
        timezone: str,
        method: str,
        year: int | None = None,
        month: int | None = None,
        day: int | None = None,
        overrides: dict[str, Any] | None = None,
        bound_nw_lat: float | None = None,
        bound_nw_lon: float | None = None,
        bound_se_lat: float | None = None,
        bound_se_lon: float | None = None,
        bounding_distance_km: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "latitude": latitude,
            "longitude": longitude,
            "elevation": elevation,
            "timezone": timezone,
            "method": sanitize_calculation_method(method),
            **{
                key: value
                for key, value in (
                    ("year", year),
                    ("month", month),
                    ("day", day),
                    ("overrides", overrides),
                )
                if value is not None
            },
        }
        if (
            bound_nw_lat is not None
            and bound_nw_lon is not None
            and bound_se_lat is not None
            and bound_se_lon is not None
        ):
            payload["boundNorthWest"] = {"latitude": bound_nw_lat, "longitude": bound_nw_lon}
            payload["boundSouthEast"] = {"latitude": bound_se_lat, "longitude": bound_se_lon}
        if bounding_distance_km is not None:
            payload["boundingDistanceKm"] = bounding_distance_km
        return payload

    async def _request_prayer_endpoint(
        self,
        endpoint_path: str,
        *,
        latitude: float,
        longitude: float,
        elevation: float,
        timezone: str,
        method: str,
        year: int | None = None,
        month: int | None = None,
        day: int | None = None,
        overrides: dict[str, Any] | None = None,
        bound_nw_lat: float | None = None,
        bound_nw_lon: float | None = None,
        bound_se_lat: float | None = None,
        bound_se_lon: float | None = None,
        bounding_distance_km: float | None = None,
    ) -> Any:
        """Issue GET for standard presets or POST when overrides/bounding boxes are present."""
        cleaned_overrides = self._clean_overrides(overrides)
        has_custom_bounds = (
            bound_nw_lat is not None or bound_se_lat is not None or bounding_distance_km is not None
        )
        url = f"{self._prayer_base_url}{endpoint_path}"

        if cleaned_overrides or has_custom_bounds:
            body = self._build_prayer_payload(
                latitude=latitude,
                longitude=longitude,
                elevation=elevation,
                timezone=timezone,
                method=method,
                year=year,
                month=month,
                day=day,
                overrides=cleaned_overrides or None,
                bound_nw_lat=bound_nw_lat,
                bound_nw_lon=bound_nw_lon,
                bound_se_lat=bound_se_lat,
                bound_se_lon=bound_se_lon,
                bounding_distance_km=bounding_distance_km,
            )
            return await self._request_json("POST", url, json_body=body)

        params: dict[str, Any] = {
            "latitude": latitude,
            "longitude": longitude,
            "elevation": elevation,
            "timezone": timezone,
            "method": sanitize_calculation_method(method),
            **{
                key: value
                for key, value in (("year", year), ("month", month), ("day", day))
                if value is not None
            },
        }
        return await self._request_json("GET", url, params=params)

    async def async_get_day_times(
        self,
        *,
        latitude: float,
        longitude: float,
        timezone: str,
        elevation: float = 0.0,
        method: str = "Mwl2007",
        year: int | None = None,
        month: int | None = None,
        day: int | None = None,
        overrides: dict[str, Any] | None = None,
        bound_nw_lat: float | None = None,
        bound_nw_lon: float | None = None,
        bound_se_lat: float | None = None,
        bound_se_lon: float | None = None,
        bounding_distance_km: float | None = None,
    ) -> DailyPrayerTimes:
        """Fetch prayer times for a single Gregorian day from /v1/prayer/times."""
        data = await self._request_prayer_endpoint(
            "/prayer/times",
            latitude=latitude,
            longitude=longitude,
            elevation=elevation,
            timezone=timezone,
            method=method,
            year=year,
            month=month,
            day=day,
            overrides=overrides,
            bound_nw_lat=bound_nw_lat,
            bound_nw_lon=bound_nw_lon,
            bound_se_lat=bound_se_lat,
            bound_se_lon=bound_se_lon,
            bounding_distance_km=bounding_distance_km,
        )
        if not isinstance(data, dict):
            raise WaqtiValidationError("Expected JSON object from /v1/prayer/times")
        return DailyPrayerTimes.from_api_dict(data)

    async def async_get_month_times(
        self,
        *,
        latitude: float,
        longitude: float,
        timezone: str,
        year: int,
        month: int,
        elevation: float = 0.0,
        method: str = "Mwl2007",
        overrides: dict[str, Any] | None = None,
        bound_nw_lat: float | None = None,
        bound_nw_lon: float | None = None,
        bound_se_lat: float | None = None,
        bound_se_lon: float | None = None,
        bounding_distance_km: float | None = None,
    ) -> list[DailyPrayerTimes]:
        """Fetch full-month prayer schedule from /v1/prayer/times/month."""
        data = await self._request_prayer_endpoint(
            "/prayer/times/month",
            latitude=latitude,
            longitude=longitude,
            elevation=elevation,
            timezone=timezone,
            method=method,
            year=year,
            month=month,
            overrides=overrides,
            bound_nw_lat=bound_nw_lat,
            bound_nw_lon=bound_nw_lon,
            bound_se_lat=bound_se_lat,
            bound_se_lon=bound_se_lon,
            bounding_distance_km=bounding_distance_km,
        )
        if not isinstance(data, list) or not data:
            raise WaqtiValidationError("Expected non-empty JSON list from /v1/prayer/times/month")
        return [DailyPrayerTimes.from_api_dict(item) for item in data]

    async def async_search_mosques(
        self,
        *,
        lat: float | None = None,
        lon: float | None = None,
        query: str | None = None,
        radius_km: float = 25.0,
        size: int = 25,
    ) -> list[MosqueSearchHit]:
        """Search published mosques on mosques.waqti.app."""
        params: dict[str, Any] = {
            "format": "sync",
            "size": min(max(1, size), 25),
        }
        if query and len(query.strip()) >= 2:
            params["q"] = query.strip()
        if lat is not None and lon is not None:
            params["lat"] = lat
            params["lon"] = lon
            params["radiusKm"] = min(max(0.5, radius_km), 50.0)
            if not query:
                params["sort"] = "distance"

        url = f"{self._mosque_base_url}/mosques"
        data = await self._request_json("GET", url, params=params)
        if not isinstance(data, list):
            raise WaqtiValidationError("Expected JSON list from /api/v1/mosques?format=sync")
        return [MosqueSearchHit.from_api_dict(item) for item in data if isinstance(item, dict)]

    async def async_get_mosque(self, identifier: str) -> MosqueProfile:
        """Fetch a single published mosque profile (including method & overrides)."""
        clean_id = extract_mosque_identifier(identifier)
        url = f"{self._mosque_base_url}/mosques/{clean_id}"
        data = await self._request_json("GET", url)
        if not isinstance(data, dict):
            raise WaqtiValidationError("Expected JSON object from /api/v1/mosques/{idOrSlug}")
        return MosqueProfile.from_api_dict(data)
