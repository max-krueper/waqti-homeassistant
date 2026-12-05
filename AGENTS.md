---
description: Waqti Home Assistant integration rules covering clean-code gates, modular architecture, high-latitude & Russia prayer-time invariants, and layperson-friendly automation blueprints.
---

# Agent Instructions for `waqti-homeassistant`

Follow these standards on every change to keep the repository modular, human-readable, and production-grade for Home Assistant, HACS, and public GitHub contributors.

## 1. Clean Code & Human Readability

- **Optimize for human readers:** Keep functions focused and single-purpose with shallow nesting and early returns. Never duplicate logic across functions or branches; extract small shared helpers instead.
- **Comments & docstrings:** Give every public class, function, and helper a concise docstring. Comment *why* a non-obvious constraint exists (for example DST fold checks or high-latitude midnight rollovers), not *what* obvious code does. Avoid nested ternaries.
- **Enforced lint & typing limits (`pyproject.toml`):**
  - Formatting: `ruff format` style, strict `100`-character line limit (`E501`).
  - Complexity on `custom_components/`: McCabe complexity `<= 10` (`C901`), branches `<= 12` (`PLR0912`), statements `<= 50` (`PLR0915`), plus `RSE` and `TID`.
  - Typing: full `mypy --strict` compliance across both `custom_components/waqti/` and `tests/`.

## 2. Architecture & Module Boundaries

- **Zero-HA-import boundary (`custom_components/waqti/api/`):** `client.py`, `exceptions.py`, `iqamah.py`, `models.py`, `qibla.py`, and `__init__.py` MUST contain **zero** `homeassistant` imports (enforced by `test_api_package_has_no_homeassistant_imports`) so the package remains extractable to PyPI (`aiowaqti`).
- **Keep responsibilities separated:**
  - `models.py`: Runtime dataclasses (`WaqtiCoordinatorData`, `WaqtiComputedState`, `WaqtiScheduledEvent`, `ResolvedJumuahShift`, `ResolvedEidPrayer`) and pure timezone/date helpers (`resolve_zoneinfo`, `resolve_taraweeh_datetime`, `month_key`).
  - `coordinator.py`: Monthly `.storage` caching, 12h Mosque Network Sync diffing, offline fallback, Repair issues, and backward-compatible re-exports (`__all__`).
  - `schedule_engine.py`: Zero-polling scheduler using `async_track_point_in_utc_time` (never introduce periodic 60-second polling loops).
  - `flow_helpers.py` & `config_flow.py`: Keep voluptuous schema builders and field validators in `flow_helpers.py`; keep flow step methods in `config_flow.py` short and readable.
  - `entity.py` / platforms (`sensor.py`, `binary_sensor.py`, `event.py`, `calendar.py`, `image.py`, `device_trigger.py`): Shared `WaqtiEntity`, `PARALLEL_UPDATES = 0`, and automatic stale-entity cleanup via `async_cleanup_stale_entities`.
- **Metadata & storage parity:** Preserve `.storage/waqti.<entry_id>` formats, `ConfigEntry` keys, entity `unique_id`s, `manifest.json` key order (`domain`, `name`, then alphabetical for hassfest), and 100% key-path parity across `strings.json` and `translations/{en,de,ar,tr}.json`.

## 3. Astronomical, High-Latitude & Guardrail Invariants

- **Post-midnight Ishaa & Taraweeh (`00:10`, `00:25`):** Daily overrides, fixed Iqamah rules, and Taraweeh schedules with `hour < 12` that fall `<= Maghrib` / `< Adhan` must roll forward to `day_date + 1`.
- **Subpolar pre-midnight Fajr (e.g., `23:50` in Russia):** Fajr overrides and Iqamah rules with `hour >= 12` that fall `>= Shuruk` must roll back to `day_date - 1`. Emitted events must preserve `prayer_date` and `prayer_weekday` so Thursday `23:50` Fajr triggers treat it as Friday's morning, and sensors must expose `next_occurrence` across `today`, `tomorrow`, and `day_after_tomorrow`.
- **DST & clock-jump safety:** Preserve `fold=0` / `fold=1` round-trip validation in `local_hhmm_to_utc`, `previous` month day-1 `< 06:00` prefetching, and `MAX_EVENT_STALENESS_SECONDS = 90` suppression in `WaqtiScheduleEngine._process_due_events`.

## 4. Layperson-Friendly Automation Blueprints (`blueprints/automation/waqti/*.yaml`)

- **Clarity for non-technical users:** Every blueprint must be self-explanatory for volunteers, mosque caretakers, and families with zero Home Assistant or YAML experience:
  - Top-level `blueprint.description` must explain behavior in plain English and include a `**How it works step by step:**` bullet list.
  - Organize all inputs into numbered `BLUEPRINT_INPUT_SECTION_SCHEMA` sections (`name`, `icon`, `description`, `collapsed`, `input`), placing optional/advanced settings in `collapsed: true`.
  - Every input must have both `name` and `description`, with explicit timing choices (never hide trigger moments or implicit offsets) and step-by-step UI paths (such as `Settings -> Devices & Services -> Waqti -> Configure -> Automation lead & silence times`, **Media -> My Media** audio uploads, and Companion App `notify.mobile_app_<phone>` setup).
  - **No raw entity-ID globs:** Never include `event.*_`, `sensor.*_`, or `binary_sensor.*_` in names or descriptions; filter Waqti entity selectors with `integration: waqti`.
- **Backward compatibility & YAML pitfalls:**
  - Never rename or remove existing blueprint input keys; new optional inputs must define backwards-compatible defaults.
  - Never write multi-branch `{% if ... %}true{% else %}false{% endif %}` blocks inside `variables:` or `condition:` (Jinja renders string `'false'`, causing `or` short-circuit bugs). Always use a single `{{ ... }}` boolean expression with `| bool(false)`.
  - Always use `homeassistant.turn_on` / `homeassistant.turn_off` when targeting multi-domain entity selectors (such as `switch` + `input_boolean` or `light` + `switch`).

## 5. Mandatory Verification Before Finishing

Run all four checks inside `.venv` after any Python, translation, manifest, or blueprint edit and ensure all pass:

```bash
.venv/bin/ruff format --check custom_components tests
.venv/bin/ruff check custom_components tests
.venv/bin/mypy custom_components/waqti tests
.venv/bin/pytest tests/ -v --cov=custom_components.waqti --cov-report=term-missing --cov-fail-under=93 --timeout=15
```
