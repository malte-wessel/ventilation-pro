"""Tests for the config flow (house), the options flow and the room subentry flow."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, SubentryFlowContext
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ventilation_pro.const import DOMAIN, SUBENTRY_ROOM, TITLE
from custom_components.ventilation_pro.store import VentilationStore
from tests.python.conftest import (
    FRONT_DOOR,
    HOUSE_OPTIONS,
    KITCHEN,
    KITCHEN_WINDOW,
    OUTDOOR_HUMIDITY,
    OUTDOOR_TEMPERATURE,
    Setup,
    advance,
    house_entry,
    room_id,
    set_air,
)
from tests.python.test_lifecycle import store_of, stored_room

HOUSE: dict[str, Any] = {
    "outdoor_temperature": OUTDOOR_TEMPERATURE,
    "outdoor_humidity": OUTDOOR_HUMIDITY,
    "thresholds": {},
    "limits": {},
}


async def test_user_flow_creates_the_house_with_defaults(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], HOUSE)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == TITLE
    assert result["data"] == {}
    assert result["options"] == HOUSE_OPTIONS


async def test_the_target_must_be_below_the_trigger(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    wrong = {**HOUSE, "thresholds": {"rh_trigger": 55.0, "rh_target": 55.0}}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], wrong)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "target_not_below_trigger"}
    right = {**HOUSE, "thresholds": {"rh_trigger": 58.0, "rh_target": 52.0}}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], right)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["thresholds"]["rh_target"] == 52.0


async def test_only_one_house(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, title=TITLE).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_options_flow_changes_house_settings(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, options=HOUSE_OPTIONS)
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    changed = {**HOUSE, "limits": {"below_0": 4, "max_drop": 2.0}}
    result = await hass.config_entries.options.async_configure(result["flow_id"], changed)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["limits"]["below_0"] == 4
    assert entry.options["limits"]["below_5"] == 8
    assert entry.options["limits"]["max_drop"] == 2.0
    assert entry.options["outdoor_temperature"] == OUTDOOR_TEMPERATURE

    result = await hass.config_entries.options.async_init(entry.entry_id)
    wrong = {**HOUSE, "thresholds": {"rh_target": 65.0}}
    result = await hass.config_entries.options.async_configure(result["flow_id"], wrong)
    assert result["errors"] == {"base": "target_not_below_trigger"}


# --- rooms --------------------------------------------------------------------------------------


def shown_values(result: Any) -> dict[str, Any]:
    """What a form shows per field: its suggested value, else its default."""
    schema = result["data_schema"]
    assert schema is not None
    values: dict[str, Any] = {}
    for key in schema.schema:
        description = key.description or {}
        values[str(key)] = description.get("suggested_value", getattr(key, "default", None))
    return values


async def start_room(
    hass: HomeAssistant, entry: MockConfigEntry, data: dict[str, Any], room: str | None = None
) -> Any:
    """Open the room form (to add, or to change `room`) and fill in its first step."""
    context: SubentryFlowContext = {"source": SOURCE_USER}
    if room is not None:
        context = {"source": SOURCE_RECONFIGURE, "subentry_id": room_id(entry, room)}
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM), context=context
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == ("user" if room is None else "reconfigure")
    return await hass.config_entries.subentries.async_configure(result["flow_id"], data)


async def test_add_room(hass: HomeAssistant, setup_house: Setup) -> None:
    entry = await setup_house(house_entry({}))
    set_air(hass, "bedroom", humidity=64.0)
    result = await start_room(
        hass,
        entry,
        {
            "name": "Bedroom",
            "humidity_sensors": ["sensor.bedroom_humidity"],
            "contacts": [KITCHEN_WINDOW, FRONT_DOOR],
            "glass_factor": 0.6,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "details"
    # the labels carry the names of the sensors and contacts
    assert result["description_placeholders"] == {
        "temperature_1": "bedroom humidity",
        "door_1": "kitchen window",
        "cover_1": "kitchen window",
        "door_2": "front door",
        "cover_2": "front door",
    }
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"temperature_1": "sensor.bedroom_temperature", "door_2": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Bedroom"
    assert result["data"] == {
        "pairs": [
            {"temperature": "sensor.bedroom_temperature", "humidity": "sensor.bedroom_humidity"}
        ],
        "contacts": [
            {"entity": KITCHEN_WINDOW, "door": False},
            {"entity": FRONT_DOOR, "door": True},
        ],
        "glass_factor": 0.6,
    }
    await hass.async_block_till_done(wait_background_tasks=True)
    # the entry reloads with the new room
    room = hass.states.get("sensor.bedroom_ventilation")
    assert room is not None
    assert room.state == "due"


async def test_optional_sources_are_stored_when_given(hass: HomeAssistant) -> None:
    entry = house_entry({})
    entry.add_to_hass(hass)
    result = await start_room(
        hass,
        entry,
        {
            "name": "Attic office",
            "humidity_sensors": ["sensor.attic_humidity"],
            "position_contact": "sensor.attic_handle",
            "room_temperature": "climate.attic",
        },
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"temperature_1": "sensor.attic_temperature"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        "pairs": [{"temperature": "sensor.attic_temperature", "humidity": "sensor.attic_humidity"}],
        "contacts": [],
        "glass_factor": 0.7,
        "position_contact": "sensor.attic_handle",
        "room_temperature": "climate.attic",
    }


async def test_covers_and_their_glass_factor_are_stored_and_shown_again(
    hass: HomeAssistant,
) -> None:
    entry = house_entry({})
    entry.add_to_hass(hass)
    result = await start_room(
        hass,
        entry,
        {
            "name": "Bedroom",
            "humidity_sensors": ["sensor.bedroom_humidity"],
            "contacts": ["binary_sensor.window_left", "binary_sensor.window_right"],
            "glass_factor": 0.6,
            "glass_factor_covered": 0.75,
        },
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"temperature_1": "sensor.bedroom_temperature", "cover_2": "cover.shutter_right"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["contacts"] == [
        {"entity": "binary_sensor.window_left", "door": False},
        {"entity": "binary_sensor.window_right", "door": False, "cover": "cover.shutter_right"},
    ]
    assert result["data"]["glass_factor_covered"] == 0.75

    # changing the room shows the cover and the second factor again
    form = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": room_id(entry, "Bedroom")},
    )
    assert shown_values(form)["glass_factor_covered"] == 0.75
    details = await hass.config_entries.subentries.async_configure(
        form["flow_id"],
        {
            "name": "Bedroom",
            "humidity_sensors": ["sensor.bedroom_humidity"],
            "contacts": ["binary_sensor.window_left", "binary_sensor.window_right"],
        },
    )
    shown = shown_values(details)
    assert shown["cover_1"] is None
    assert shown["cover_2"] == "cover.shutter_right"
    # taking the cover and the factor away again
    done = await hass.config_entries.subentries.async_configure(
        details["flow_id"], {"temperature_1": "sensor.bedroom_temperature"}
    )
    assert done["type"] is FlowResultType.ABORT  # covers are not contacts: no question
    data = entry.subentries[room_id(entry, "Bedroom")].data
    assert all("cover" not in contact for contact in data["contacts"])
    assert "glass_factor_covered" not in data


async def test_the_temperature_sensor_of_the_same_device_is_suggested(
    hass: HomeAssistant,
) -> None:
    entry = house_entry({})
    entry.add_to_hass(hass)
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Nursery")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=source.entry_id, identifiers={("test", "thermostat")}
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    registry = er.async_get(hass)
    for key, device_class in (("battery", "battery"), ("t", "temperature"), ("h", "humidity")):
        registry.async_get_or_create(
            "sensor",
            "test",
            f"thermostat_{key}",
            suggested_object_id=f"thermostat_{key}",
            device_id=device.id,
            original_device_class=device_class,
        )
    registry.async_get_or_create("sensor", "test", "lonely_h", suggested_object_id="lonely_h")

    result = await start_room(
        hass, entry, {"humidity_sensors": ["sensor.thermostat_h", "sensor.lonely_h"]}
    )
    assert shown_values(result) == {
        "temperature_1": "sensor.thermostat_t",
        "temperature_2": None,
    }
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"temperature_1": "sensor.thermostat_t", "temperature_2": "sensor.thermostat_t"},
    )
    # without a name the room is called after the area of its first sensor's device
    assert result["title"] == "Nursery"


async def test_room_name_defaults_to_the_area_else_the_sensor(hass: HomeAssistant) -> None:
    entry = house_entry({})
    entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Bathroom")
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create("sensor", "test", "bath_h", suggested_object_id="bath_h")
    registry.async_update_entity(sensor.entity_id, area_id=area.id)
    hass.states.async_set("sensor.somewhere_h", "50", {"friendly_name": "Somewhere"})

    result = await start_room(hass, entry, {"humidity_sensors": ["sensor.bath_h"]})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"temperature_1": "sensor.bath_t"}
    )
    assert result["title"] == "Bathroom"
    result = await start_room(
        hass, entry, {"name": "  ", "humidity_sensors": ["sensor.somewhere_h"]}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"temperature_1": "sensor.somewhere_t"}
    )
    assert result["title"] == "Somewhere"


async def test_a_room_needs_a_humidity_sensor_and_not_too_many_of_anything(
    hass: HomeAssistant,
) -> None:
    entry = house_entry({})
    entry.add_to_hass(hass)
    result = await start_room(hass, entry, {"humidity_sensors": []})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"humidity_sensors": "no_humidity_sensor"}
    many = [f"sensor.h{i}" for i in range(7)]
    result = await start_room(hass, entry, {"humidity_sensors": many})
    assert result["errors"] == {"humidity_sensors": "too_many_sensors"}
    contacts = [f"binary_sensor.c{i}" for i in range(9)]
    result = await start_room(
        hass, entry, {"humidity_sensors": ["sensor.h0"], "contacts": contacts}
    )
    assert result["errors"] == {"contacts": "too_many_contacts"}
    # a cover keeps the pane warmer, never colder
    colder = {"humidity_sensors": ["sensor.h0"], "glass_factor": 0.7, "glass_factor_covered": 0.6}
    result = await start_room(hass, entry, colder)
    assert result["errors"] == {"glass_factor_covered": "covered_factor_below_factor"}
    result = await start_room(hass, entry, {**colder, "glass_factor_covered": 0.7})
    assert result["step_id"] == "details"


async def test_changing_a_room_shows_what_it_has_and_keeps_what_it_learned(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry({"Kitchen": {**KITCHEN, "room_temperature": "climate.kitchen"}})
    kitchen = room_id(entry, "Kitchen")
    hass_storage[DOMAIN] = store_of({kitchen: stored_room()})
    await setup_house(entry)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": kitchen},
    )
    shown = shown_values(result)
    assert shown["name"] == "Kitchen"
    assert shown["humidity_sensors"] == ["sensor.kitchen_humidity"]
    assert shown["room_temperature"] == "climate.kitchen"

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "Kitchen",
            "humidity_sensors": ["sensor.kitchen_humidity"],
            "contacts": [KITCHEN_WINDOW],
            "glass_factor": 0.55,
        },
    )
    assert result["step_id"] == "details"
    # the second step knows the room's temperature sensor and door flags
    suggested = shown_values(result)
    assert suggested["temperature_1"] == "sensor.kitchen_temperature"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"temperature_1": "sensor.kitchen_temperature", "door_1": False}
    )
    # the same contacts: no question about what it learned
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.subentries[kitchen].data["glass_factor"] == 0.55
    assert "room_temperature" not in entry.subentries[kitchen].data
    assert (
        hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]["rates"]["1"]["open"]["sessions"]
        == 3
    )


async def change_contacts(hass: HomeAssistant, entry: MockConfigEntry, *, keep: bool) -> Any:
    """Give the kitchen another contact and answer the question about what it learned."""
    result = await start_room(
        hass,
        entry,
        {
            "name": "Kitchen",
            "humidity_sensors": ["sensor.kitchen_humidity"],
            "contacts": [FRONT_DOOR],
        },
        room="Kitchen",
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"temperature_1": "sensor.kitchen_temperature", "door_1": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "learning"
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"keep_learning": keep}
    )


def learned_store(entry: MockConfigEntry) -> dict[str, Any]:
    return store_of(
        {room_id(entry, "Kitchen"): stored_room(), room_id(entry, "Hall"): stored_room()}
    )


async def test_changed_contacts_ask_whether_to_keep_what_the_room_learned(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    hass_storage[DOMAIN] = learned_store(entry)
    await setup_house(entry)
    result = await change_contacts(hass, entry, keep=True)
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.subentries[kitchen].data["contacts"] == [{"entity": FRONT_DOOR, "door": True}]
    assert (
        hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]["rates"]["1"]["open"]["sessions"]
        == 3
    )


async def test_changed_contacts_can_make_the_room_start_over(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = house_entry()
    kitchen, hall = room_id(entry, "Kitchen"), room_id(entry, "Hall")
    hass_storage[DOMAIN] = learned_store(entry)
    await setup_house(entry)
    result = await change_contacts(hass, entry, keep=False)
    assert result["type"] is FlowResultType.ABORT
    await advance(hass, freezer, 60)
    rooms = hass_storage[DOMAIN]["data"]["rooms"]
    assert rooms[kitchen]["learned"]["rates"] == {}
    assert rooms[hall]["learned"]["rates"]["1"]["open"]["sessions"] == 3


async def test_starting_over_holds_when_a_sensor_reports_before_the_reload(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    hass_storage[DOMAIN] = learned_store(entry)
    await setup_house(entry)
    drop = VentilationStore.async_drop

    async def drop_then_report(store: VentilationStore, room: str) -> None:
        await drop(store, room)
        set_air(hass, "kitchen", humidity=47.0)  # the old room is still running

    with patch.object(VentilationStore, "async_drop", drop_then_report):
        await change_contacts(hass, entry, keep=False)
    await advance(hass, freezer, 60)
    assert hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]["rates"] == {}


async def test_the_pickers_leave_out_the_integrations_own_entities(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    entry = await setup_house()
    own_sensors = {
        "sensor.kitchen_ventilation",
        "sensor.kitchen_ventilation_dew_point",
        "sensor.hall_ventilation_glass_temperature",  # disabled ones too
        "sensor.ventilation_rooms_to_ventilate",
    }
    own_contacts = {
        "binary_sensor.kitchen_ventilation_condensation_risk",
        "binary_sensor.hall_ventilation_condensation_risk",
    }

    def pickers(result: Any) -> dict[str, Any]:
        fields = result["data_schema"].schema.items()
        return {str(key): field.config for key, field in fields if hasattr(field, "config")}

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )
    room = pickers(result)
    assert own_contacts <= set(room["contacts"]["exclude_entities"])
    # the room's own highest humidity is a humidity sensor too: it must not feed itself
    assert "sensor.kitchen_ventilation_humidity" in room["humidity_sensors"]["exclude_entities"]
    assert own_sensors <= set(room["position_contact"]["exclude_entities"])
    assert own_sensors <= set(room["room_temperature"]["exclude_entities"])
    # the room temperature is a thermostat or a temperature sensor, not any sensor
    assert room["room_temperature"]["filter"] == [
        {"domain": ["climate"]},
        {"domain": ["sensor"], "device_class": ["temperature"]},
    ]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"humidity_sensors": ["sensor.kitchen_humidity"]}
    )
    assert own_sensors <= set(pickers(result)["temperature_1"]["exclude_entities"])

    house = await hass.config_entries.options.async_init(entry.entry_id)
    assert own_sensors <= set(pickers(house)["outdoor_temperature"]["exclude_entities"])
    assert own_sensors <= set(pickers(house)["outdoor_humidity"]["exclude_entities"])


async def test_a_room_can_start_over_while_the_integration_is_not_loaded(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry()
    entry.add_to_hass(hass)
    kitchen, hall = room_id(entry, "Kitchen"), room_id(entry, "Hall")
    hass_storage[DOMAIN] = learned_store(entry)
    result = await change_contacts(hass, entry, keep=False)
    assert result["type"] is FlowResultType.ABORT
    assert set(hass_storage[DOMAIN]["data"]["rooms"]) == {hall}
    assert kitchen not in hass_storage[DOMAIN]["data"]["rooms"]


async def test_starting_over_leaves_a_store_from_a_newer_version_alone(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry()
    entry.add_to_hass(hass)
    newer = {"version": 2, "minor_version": 1, "key": DOMAIN, "data": {"whatever": True}}
    hass_storage[DOMAIN] = newer
    result = await change_contacts(hass, entry, keep=False)
    assert result["type"] is FlowResultType.ABORT
    assert hass_storage[DOMAIN] == newer
