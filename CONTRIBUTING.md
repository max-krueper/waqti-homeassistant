# Contributing to Waqti for Home Assistant

Thank you for helping improve `waqti-homeassistant`! This guide explains how the codebase is organized, highlights critical prayer-time edge cases, and lists the quality checks required before opening a pull request.

---

## Architecture Overview

The integration is intentionally split into a framework-agnostic API layer and a thin Home Assistant layer so components remain modular, testable, and easy to extract later (`aiowaqti` on PyPI):

```text
custom_components/waqti/
├── api/                         # Pure Python + aiohttp (ZERO Home Assistant imports)
│   ├── __init__.py              # Public API re-exports
│   ├── client.py                # WaqtiApiClient with bounded JSON reads & 502/503/504 backoff
│   ├── exceptions.py            # Typed exceptions (Connection, RateLimit, NotFound, Validation)
│   ├── iqamah.py                # DST fold handling, daily overrides & all Iqamah rules
│   ├── models.py                # Frozen dataclasses, JSON parsers & PNG/JPEG logo validation
│   └── qibla.py                 # WGS-84 Vincenty geodesic Qibla bearing & distance
├── __init__.py                  # Entry lifecycle & waqti.refresh_schedule service setup
├── const.py                     # Domain constants, option keys & User-Agent builder
├── models.py                    # Runtime dataclasses & pure date/timezone helpers
├── coordinator.py               # WaqtiDataUpdateCoordinator (.storage cache & 12h Mosque Sync)
├── schedule_engine.py           # Zero-polling UTC boundary timer & event/state engine
├── config_flow.py               # Initial setup, Reconfigure & Options flow state machine
├── flow_helpers.py              # Voluptuous schemas & form validators for flows
├── entity.py                    # Base WaqtiEntity & stale-entity registry cleanup
├── sensor.py                    # Prayer, Iqamah, Jumu'ah, Ramadan/Eid & Mosque sensors
├── binary_sensor.py             # Karahah, fasting, Ramadan & congregation window binary sensors
├── event.py                     # EventEntity for automations and blueprints
├── calendar.py                  # CalendarEntity with on-demand month caching
├── image.py                     # Mosque logo ImageEntity
└── device_trigger.py            # Visual Home Assistant UI device triggers
```

### Design Principles

1. **Zero-HA-Import Boundary (`api/`):** Every module inside `custom_components/waqti/api/` must remain completely free of `homeassistant` imports (enforced by `test_api_package_has_no_homeassistant_imports`).
2. **Monthly `.storage` Caching:** `WaqtiDataUpdateCoordinator` fetches one calendar month at a time, persists it in `.storage/waqti.<entry_id>`, prefetches next month starting on day `25` (plus the previous month before `06:00` on day `1` to handle post-midnight continuity), and falls back gracefully when offline.
3. **Zero-Polling Intraday Transitions:** `WaqtiScheduleEngine` computes all transition timestamps up front and schedules a single point-in-time UTC callback via `async_track_point_in_utc_time`, rather than polling every minute.

---

## Domain Edge Cases to Preserve

- **High-Latitude Post-Midnight Ishaa (`00:10` / `00:25`):** Daily overrides or fixed Iqamah times earlier in the morning than Maghrib (`hour < 12`) automatically roll forward to `day_date + 1`.
- **Subpolar Pre-Midnight Fajr (e.g., `23:50` in Russia):** Dawn Fajr falling before `00:00` rolls back to `day_date - 1` when `hour >= 12` and `>= Shuruk`. Events carry `prayer_date` and `prayer_weekday` so Friday automations still treat Thursday `23:50` Fajr as Friday's morning.
- **Daylight Saving Time Fall-Back Transitions:** `local_hhmm_to_utc` checks `fold=0` and `fold=1` round-trips so ambiguous wall-clock times resolve reliably.
- **Reboot / VM Suspend Guardrail:** `WaqtiScheduleEngine` suppresses any scheduled event older than `90` seconds (`MAX_EVENT_STALENESS_SECONDS`) when catching up after downtime, preventing delayed Adhan or lock triggers from firing hours late.

---

## Development Setup & Quality Checks

Create or activate the virtual environment and install development dependencies:

```bash
uv venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Run the exact CI quality gates locally before pushing:

```bash
ruff format --check custom_components tests
ruff check custom_components tests
mypy custom_components/waqti tests
pytest tests/ -v --cov=custom_components.waqti --cov-report=term-missing --cov-fail-under=93
```

### Coding Standards Enforced by CI

- **Formatting & Line Length:** Standard `ruff format` style with a strict `100`-character line limit (`E501`).
- **Low Complexity:** Every function/method in `custom_components/` must stay within McCabe complexity `<= 10` (`C901`), `<= 12` branches (`PLR0912`), and `<= 50` statements (`PLR0915`).
- **Strict Typing:** Full `mypy --strict` compliance with explicit annotations.
- **Blueprint Validation:** All files in `blueprints/automation/waqti/*.yaml` must pass Home Assistant's `AUTOMATION_BLUEPRINT_SCHEMA` and `PLATFORM_SCHEMA` checks in `tests/test_manifest_and_blueprints.py`, with layperson-friendly sections and descriptions.
