"""Strings and icons agree with each other and with what the entities use."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from custom_components.ventilation_pro.config_flow import MAX_CONTACTS, MAX_PAIRS
from custom_components.ventilation_pro.engine.model import (
    Opening,
    Reason,
    Severity,
    State,
    WaitingFor,
)

PACKAGE = Path(__file__).parent.parent.parent / "custom_components" / "ventilation_pro"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((PACKAGE / name).read_text())
    return data


def keys(tree: dict[str, Any], prefix: str = "") -> set[str]:
    found: set[str] = set()
    for key, value in tree.items():
        path = f"{prefix}.{key}" if prefix else key
        found |= keys(value, path) if isinstance(value, dict) else {path}
    return found


def test_the_translations_have_the_same_keys_as_the_strings() -> None:
    strings = keys(load("strings.json"))
    for language in ("en", "de"):
        assert keys(load(f"translations/{language}.json")) == strings, language


def test_english_is_the_source() -> None:
    assert load("translations/en.json") == load("strings.json")


def test_every_icon_belongs_to_an_entity_or_action_with_strings() -> None:
    strings = load("strings.json")
    icons = load("icons.json")
    for platform, entities in icons["entity"].items():
        for key, icon in entities.items():
            entity = strings["entity"][platform][key]  # KeyError: an icon for nothing
            for state in icon.get("state", {}):
                assert state in entity["state"], f"{platform}.{key}: {state}"
    assert set(icons["services"]) == set(strings["services"])


def test_every_state_the_engine_knows_is_translated() -> None:
    for language in ("en", "de"):
        sensor = load(f"translations/{language}.json")["entity"]["sensor"]["ventilation"]
        attributes = sensor["state_attributes"]
        assert set(sensor["state"]) == set(State)
        assert set(attributes["reason"]["state"]) == set(Reason)
        assert set(attributes["severity"]["state"]) == set(Severity)
        assert set(attributes["waiting_for"]["state"]) == set(WaitingFor)
        assert set(attributes["opening"]["state"]) == set(Opening)


def test_the_details_step_has_a_label_for_every_sensor_and_contact() -> None:
    data = load("strings.json")["config_subentries"]["room"]["step"]["details"]["data"]
    assert {f"temperature_{i}" for i in range(1, MAX_PAIRS + 1)} <= set(data)
    assert {f"door_{i}" for i in range(1, MAX_CONTACTS + 1)} <= set(data)
