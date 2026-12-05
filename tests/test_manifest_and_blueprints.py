"""Validation tests for manifest, HACS metadata, translations, icons, and blueprints."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from homeassistant.components.automation.config import (
    AUTOMATION_BLUEPRINT_SCHEMA,
    PLATFORM_SCHEMA,
)
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.util import yaml as ha_yaml

from custom_components.waqti import (
    binary_sensor,
    calendar,
    event,
    image,
    sensor,
)
from custom_components.waqti.api import ASR_METHODS, FAJR_MODES
from custom_components.waqti.const import INTEGRATION_VERSION
from custom_components.waqti.flow_helpers import option_to_asr_method, option_to_fajr_mode

_TRANSLATION_KEY_RE = re.compile(r"^(?!-|_)[a-z0-9-_]+(?<!-|_)$")
_URL_RE = re.compile(r"https?://|\bwww\.")
_SINGLE_QUOTED_PLACEHOLDER_RE = re.compile(r"'\{[^}]+\}'")
_PLACEHOLDER_RE = re.compile(r"\{([^}]+)\}")

ROOT_DIR = Path(__file__).resolve().parent.parent
INTEGRATION_DIR = ROOT_DIR / "custom_components" / "waqti"
BLUEPRINTS_DIR = ROOT_DIR / "blueprints" / "automation" / "waqti"


def _collect_key_paths(obj: Any, prefix: str = "") -> set[str]:
    paths: set[str] = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            full = f"{prefix}.{key}" if prefix else str(key)
            paths.add(full)
            paths |= _collect_key_paths(value, full)
    return paths


def _collect_leaf_strings(obj: Any, prefix: str = "") -> dict[str, str]:
    leaves: dict[str, str] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            full = f"{prefix}.{key}" if prefix else str(key)
            leaves.update(_collect_leaf_strings(value, full))
    elif isinstance(obj, str):
        leaves[prefix] = obj
    return leaves


def _collect_invalid_keys(obj: Any, prefix: str = "") -> list[str]:
    invalid: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            full = f"{prefix}.{key}" if prefix else str(key)
            if not _TRANSLATION_KEY_RE.match(str(key)):
                invalid.append(full)
            invalid.extend(_collect_invalid_keys(value, full))
    return invalid


def test_manifest_keys_and_order() -> None:
    """Ensure manifest.json follows strict hassfest key order and metadata."""
    manifest = json.loads((INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8"))
    keys = list(manifest.keys())
    expected = ["domain", "name", *sorted(k for k in keys if k not in ("domain", "name"))]
    assert keys == expected
    assert manifest["domain"] == "waqti"
    assert manifest["config_flow"] is True
    assert manifest["codeowners"] == ["@max-krueper"]
    assert manifest["requirements"] == []

    pyproject_raw = (ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8")
    pyproject = tomllib.loads(pyproject_raw)
    assert manifest["version"] == INTEGRATION_VERSION == pyproject["project"]["version"]
    assert pyproject["tool"]["setuptools"]["packages"] == []
    assert "." in pyproject["tool"]["pytest"]["ini_options"]["pythonpath"]
    assert (ROOT_DIR / "LICENSE").exists()
    assert (ROOT_DIR / "NOTICE").exists()
    assert (INTEGRATION_DIR / "py.typed").exists()
    assert (INTEGRATION_DIR / "api" / "py.typed").exists()
    assert (INTEGRATION_DIR / "services.yaml").exists()

    for platform_mod in (sensor, binary_sensor, event, calendar, image):
        assert platform_mod.PARALLEL_UPDATES == 0


def test_hacs_and_icons_json_valid() -> None:
    """Verify hacs.json and icons.json are valid and non-empty."""
    hacs = json.loads((ROOT_DIR / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"]
    assert hacs["render_readme"] is True

    icons = json.loads((INTEGRATION_DIR / "icons.json").read_text(encoding="utf-8"))
    assert "sensor" in icons["entity"]
    assert "binary_sensor" in icons["entity"]
    assert "event" in icons["entity"]
    assert "calendar" in icons["entity"]
    assert "image" in icons["entity"]
    assert "refresh_schedule" in icons["services"]


def test_translations_parity() -> None:
    """Ensure all translation files match strings.json and hassfest rules."""
    strings_raw = (INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8")
    strings = json.loads(strings_raw)
    expected_paths = _collect_key_paths(strings)
    strings_leaves = _collect_leaf_strings(strings)

    selector_cfg = strings["selector"]
    assert {option_to_asr_method(k) for k in selector_cfg["asr_method"]["options"]} == set(
        ASR_METHODS
    )
    assert {option_to_fajr_mode(k) for k in selector_cfg["fajr_mode"]["options"]} == set(FAJR_MODES)

    files = [
        ("strings.json", INTEGRATION_DIR / "strings.json"),
        *[
            (f"{lang}.json", INTEGRATION_DIR / "translations" / f"{lang}.json")
            for lang in ("en", "de", "ar", "tr")
        ],
    ]
    for label, path in files:
        assert path.exists(), f"Missing translation {label}"
        raw_text = path.read_text(encoding="utf-8")
        if label == "en.json":
            assert raw_text == strings_raw
        data = json.loads(raw_text)
        assert _collect_key_paths(data) == expected_paths, label
        assert not _collect_invalid_keys(data), f"Invalid keys in {label}"

        for leaf_path, val in _collect_leaf_strings(data).items():
            assert not _URL_RE.search(val), f"URL in {label}:{leaf_path}"
            assert not _SINGLE_QUOTED_PLACEHOLDER_RE.search(val), (
                f"Single-quoted placeholder in {label}:{leaf_path}"
            )
            assert set(_PLACEHOLDER_RE.findall(val)) == set(
                _PLACEHOLDER_RE.findall(strings_leaves[leaf_path])
            ), f"Placeholder mismatch in {label}:{leaf_path}"


def test_blueprints_valid_schema_and_dashboard_yaml() -> None:
    """Validate all Waqti automation blueprints, layperson sections, and dashboard YAML."""
    yaml_files = sorted(BLUEPRINTS_DIR.glob("*.yaml"))
    assert len(yaml_files) == 10

    sample_inputs_by_file: dict[str, dict[str, Any]] = {
        "home_adhan_media_player.yaml": {
            "prayer_event_entity": "event.masjid_prayer_event",
            "target_speakers": {"entity_id": "media_player.hall_speaker"},
        },
        "mosque_pa_and_iqamah.yaml": {
            "prayer_event_entity": "event.masjid_prayer_event",
            "pa_amplifier_switch": "switch.pa_amp",
        },
        "mosque_wudu_water_manager.yaml": {
            "prayer_event_entity": "event.masjid_prayer_event",
            "recirculation_pump_switches": ["switch.wudu_pump"],
        },
        "mosque_jumuah_ventilation_and_overflow.yaml": {
            "prayer_event_entity": "event.masjid_prayer_event",
            "ventilation_fans": ["fan.hall_fan"],
        },
        "mosque_displays_and_exterior_lights.yaml": {
            "prayer_event_entity": "event.masjid_prayer_event",
            "masjid_tv_entities": ["media_player.lobby_tv"],
        },
        "mosque_night_closing_check.yaml": {
            "prayer_event_entity": "event.masjid_prayer_event",
            "non_essential_switches_and_lights": ["switch.tea_urn"],
        },
    }
    forbidden_jargon = ("event.*_", "sensor.*_", "binary_sensor.*_")

    for bp_path in yaml_files:
        raw = ha_yaml.load_yaml_dict(str(bp_path))
        bp = Blueprint(
            raw,
            expected_domain="automation",
            path=str(bp_path),
            schema=AUTOMATION_BLUEPRINT_SCHEMA,
        )
        assert bp.domain == "automation"
        assert "prayer_event_entity" in bp.inputs
        assert str(raw["blueprint"]["source_url"]).endswith(
            f"/blueprints/automation/waqti/{bp_path.name}"
        )

        bp_desc = str(raw["blueprint"].get("description", ""))
        assert "**How it works step by step:**" in bp_desc

        sections = raw["blueprint"]["input"]
        assert len(sections) >= 3
        for section_key, section in sections.items():
            assert isinstance(section, dict), f"{bp_path.name}:{section_key} must be a section"
            assert str(section.get("name", "")).strip(), (
                f"{bp_path.name}:{section_key} missing name"
            )
            assert str(section.get("description", "")).strip(), (
                f"{bp_path.name}:{section_key} missing description"
            )
            assert str(section.get("icon", "")).startswith("mdi:"), (
                f"{bp_path.name}:{section_key} missing icon"
            )
            assert isinstance(section.get("collapsed"), bool), (
                f"{bp_path.name}:{section_key} missing collapsed"
            )
            assert isinstance(section.get("input"), dict), (
                f"{bp_path.name}:{section_key} missing input dict"
            )
            for term in forbidden_jargon:
                assert term not in section["name"]
                assert term not in section["description"]

        for input_key, input_cfg in bp.inputs.items():
            assert isinstance(input_cfg, dict)
            inp_name = str(input_cfg.get("name", "")).strip()
            inp_desc = str(input_cfg.get("description", "")).strip()
            assert inp_name, f"{bp_path.name}:{input_key} missing name"
            assert inp_desc, f"{bp_path.name}:{input_key} missing description"
            for term in forbidden_jargon:
                assert term not in inp_name, f"{bp_path.name}:{input_key} contains jargon {term}"
                assert term not in inp_desc, f"{bp_path.name}:{input_key} contains jargon {term}"

        provided_inputs = sample_inputs_by_file.get(
            bp_path.name, {"prayer_event_entity": "event.masjid_prayer_event"}
        )
        bp_inputs = BlueprintInputs(
            bp, {"use_blueprint": {"path": bp_path.name, "input": provided_inputs}}
        )
        bp_inputs.validate()
        substituted = bp_inputs.async_substitute()
        validated_cfg = PLATFORM_SCHEMA({**substituted, "id": bp_path.stem, "alias": bp.name})
        assert validated_cfg["alias"] == bp.name

    dashboard_path = ROOT_DIR / "examples" / "dashboards" / "waqti_wall_tablet_dashboard.yaml"
    assert dashboard_path.exists()
    dashboard = ha_yaml.load_yaml_dict(str(dashboard_path))
    assert dashboard["path"] == "waqti"
    assert len(dashboard["sections"]) == 3
