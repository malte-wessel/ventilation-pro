"""Repair issues: a room or the house says which of its entities are gone."""

from __future__ import annotations

from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.ventilation_pro.const import DOMAIN
from tests.python.conftest import (
    HOUSE_OPTIONS,
    KITCHEN,
    Setup,
    advance,
    house_entry,
    room_id,
    set_contact,
)

GRACE = 5 * 60
WITH_GONE: dict[str, Any] = {
    **KITCHEN,
    "contacts": [
        {"entity": "binary_sensor.kitchen_window", "door": False},
        {"entity": "binary_sensor.gone_window", "door": False},
    ],
    "position_contact": "sensor.gone_handle",
}


def issues(hass: HomeAssistant) -> dict[str, ir.IssueEntry]:
    """The integration's repair issues by id."""
    return {
        issue_id: issue
        for (domain, issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    }


async def test_a_room_reports_its_entities_that_are_gone(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_house(house_entry({"Kitchen": WITH_GONE}))
    found = issues(hass)
    assert list(found) == [f"room_sources_missing_{room_id(entry, 'Kitchen')}"]
    issue = next(iter(found.values()))
    assert issue.translation_key == "room_sources_missing"
    assert issue.translation_placeholders == {
        "room": "Kitchen",
        "entities": "binary_sensor.gone_window, sensor.gone_handle",
    }
    assert issue.severity is ir.IssueSeverity.WARNING

    # one of them is back: the issue names what is left
    set_contact(hass, "binary_sensor.gone_window", is_open=False)
    await hass.async_block_till_done()
    placeholders = next(iter(issues(hass).values())).translation_placeholders
    assert placeholders is not None
    assert placeholders["entities"] == "sensor.gone_handle"
    hass.states.async_set("sensor.gone_handle", "closed")
    await hass.async_block_till_done()
    assert issues(hass) == {}


async def test_an_unavailable_entity_is_not_gone(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    await advance(hass, freezer, GRACE)
    hass.states.async_set("sensor.kitchen_humidity", "unavailable")
    hass.states.async_set("sensor.outdoor_temperature", "unknown")
    await advance(hass, freezer, GRACE)
    assert issues(hass) == {}


async def test_a_disabled_entity_is_gone_and_one_that_is_only_late_is_not(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "binary_sensor",
        "test",
        "gone_window",
        suggested_object_id="gone_window",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    # registered and enabled, but its integration has not given it a state yet
    registry.async_get_or_create("sensor", "test", "handle", suggested_object_id="gone_handle")
    await setup_house(house_entry({"Kitchen": WITH_GONE}))
    await advance(hass, freezer, GRACE)
    placeholders = next(iter(issues(hass).values())).translation_placeholders
    assert placeholders is not None
    assert placeholders["entities"] == "binary_sensor.gone_window"


async def test_the_house_reports_outdoor_sensors_that_are_gone_once(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    options = {**HOUSE_OPTIONS, "outdoor_humidity": "sensor.gone_outdoor_humidity"}
    await setup_house(house_entry(options=options))
    await advance(hass, freezer, GRACE)
    found = issues(hass)
    assert list(found) == ["outdoor_sources_missing"]  # not once per room
    assert found["outdoor_sources_missing"].translation_placeholders == {
        "entities": "sensor.gone_outdoor_humidity"
    }


async def test_a_house_without_rooms_still_reports_its_outdoor_sensors(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    options = {**HOUSE_OPTIONS, "outdoor_temperature": "sensor.gone_outdoor_temperature"}
    await setup_house(house_entry({}, options=options))
    await advance(hass, freezer, GRACE)
    assert list(issues(hass)) == ["outdoor_sources_missing"]


async def test_issues_go_with_the_integration(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    options = {**HOUSE_OPTIONS, "outdoor_humidity": "sensor.gone_outdoor_humidity"}
    entry = await setup_house(house_entry({"Kitchen": WITH_GONE}, options=options))
    await advance(hass, freezer, GRACE)
    assert len(issues(hass)) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert issues(hass) == {}
    # and nothing is raised while it is not running
    await advance(hass, freezer, 2 * GRACE)
    assert issues(hass) == {}


async def test_after_a_reload_what_is_missing_shows_at_once(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_house(house_entry({"Kitchen": WITH_GONE}))
    # set up while Home Assistant was running: its integrations are loaded, no need to wait
    assert len(issues(hass)) == 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(issues(hass)) == 1


async def test_during_a_start_other_integrations_get_time_to_load(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    hass.set_state(CoreState.starting)
    await setup_house(house_entry({"Kitchen": WITH_GONE}))
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert issues(hass) == {}
    await advance(hass, freezer, GRACE)
    assert len(issues(hass)) == 1


async def test_a_cover_that_is_gone_is_reported_too(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    room = {
        **KITCHEN,
        "contacts": [
            {"entity": "binary_sensor.kitchen_window", "door": False, "cover": "cover.gone"}
        ],
    }
    await setup_house(house_entry({"Kitchen": room}))
    placeholders = next(iter(issues(hass).values())).translation_placeholders
    assert placeholders is not None
    assert placeholders["entities"] == "cover.gone"
