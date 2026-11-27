"""Rooms in a real Home Assistant core: what the entities say as air, windows and time change."""

from __future__ import annotations

from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ventilation_pro.const import DOMAIN
from tests.python.conftest import (
    FRONT_DOOR,
    HALL,
    HOUSE_OPTIONS,
    KITCHEN,
    KITCHEN_WINDOW,
    Setup,
    advance,
    house_entry,
    room_id,
    set_air,
    set_contact,
    set_outdoor,
)
from tests.python.test_lifecycle import store_of, stored_room

ROOM = "sensor.kitchen_ventilation"
RISK = "binary_sensor.kitchen_ventilation_condensation_risk"
DEW_POINT = "sensor.kitchen_ventilation_dew_point"
COUNT = "sensor.ventilation_rooms_to_ventilate"


def state(hass: HomeAssistant, entity_id: str) -> State:
    found = hass.states.get(entity_id)
    assert found is not None, entity_id
    return found


async def test_a_dry_room_needs_nothing(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    room = state(hass, ROOM)
    assert room.state == "idle"
    assert room.attributes["minutes"] is None
    assert room.attributes["remaining_minutes"] is None
    assert room.attributes["reason"] == "none"
    assert room.attributes["severity"] == "ok"
    assert room.attributes["waiting_for"] is None
    assert room.attributes["target"] is None
    assert room.attributes["opening"] == "unknown"
    assert state(hass, RISK).state == "off"
    assert state(hass, COUNT).state == "0"
    assert state(hass, COUNT).attributes["rooms"] == []


async def test_a_humid_room_is_due(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    room = state(hass, ROOM)
    assert room.state == "due"
    assert room.attributes["reason"] == "humidity"
    assert room.attributes["severity"] == "elevated"
    assert room.attributes["minutes"] == 8  # 0 °C outside, nothing learned yet
    assert room.attributes["target"] == pytest.approx(9.5, abs=0.2)
    assert state(hass, COUNT).state == "1"
    assert state(hass, COUNT).attributes["rooms"] == ["Kitchen"]
    assert state(hass, DEW_POINT).state == "13.7"


async def test_a_cold_pane_turns_the_condensation_risk_on(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house(house_entry({"Kitchen": {**KITCHEN, "glass_factor": 0.5}}))
    set_outdoor(hass, -6.0, 80.0)
    set_air(hass, "kitchen", humidity=52.0)
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "on"
    room = state(hass, ROOM)
    assert room.state == "due"
    assert room.attributes["reason"] == "condensation"


async def test_airing_counts_down_and_ends_with_close(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_outdoor(hass, -2.0, 80.0)
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "due"

    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    room = state(hass, ROOM)
    assert room.state == "airing"
    assert room.attributes["remaining_minutes"] == 6
    assert room.attributes["waiting_for"] == "limit"
    assert room.attributes["minutes"] is None
    assert state(hass, COUNT).state == "0"

    # time alone moves the countdown
    await advance(hass, freezer, 150)
    assert state(hass, ROOM).attributes["remaining_minutes"] == 4

    set_air(hass, "kitchen", excess=4.0)  # dry enough
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "airing"  # never before three minutes
    await advance(hass, freezer, 30)
    room = state(hass, ROOM)
    assert room.state == "close"
    assert room.attributes["remaining_minutes"] == 0

    set_contact(hass, KITCHEN_WINDOW, is_open=False)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"


async def test_the_limit_ends_an_airing_that_does_not_dry_the_room(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_air(hass, "kitchen", excess=7.3)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["remaining_minutes"] == 8
    await advance(hass, freezer, 7 * 60 + 30)
    assert state(hass, ROOM).state == "airing"
    await advance(hass, freezer, 30)
    assert state(hass, ROOM).state == "close"


async def test_in_mild_weather_a_window_is_just_open(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house()
    set_outdoor(hass, 18.0, 60.0)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    room = state(hass, ROOM)
    assert room.state == "open"
    assert room.attributes["remaining_minutes"] is None


async def test_a_front_door_is_no_airing_until_it_stays_open(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    hall = "sensor.hall_ventilation"
    set_air(hass, "hall", humidity=63.0)
    set_contact(hass, FRONT_DOOR, is_open=True)
    await hass.async_block_till_done()
    assert state(hass, hall).state == "due"  # a door that just opened counts as closed
    await advance(hass, freezer, 4 * 60 + 30)
    assert state(hass, hall).state == "due"
    await advance(hass, freezer, 30)
    room = state(hass, hall)
    assert room.state == "airing"  # five minutes open
    assert room.attributes["remaining_minutes"] == 3  # of the eight at 0 °C


async def test_a_window_opened_in_a_room_that_needs_no_airing_is_just_open(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    for _ in range(4):  # no countdown, and no "close" after the minimum or the limit
        room = state(hass, ROOM)
        assert room.state == "open"
        assert room.attributes["remaining_minutes"] is None
        assert room.attributes["waiting_for"] is None
        await advance(hass, freezer, 4 * 60)
    # the room turns humid with the window open: now it is an airing, counted from here
    set_air(hass, "kitchen", humidity=64.0)
    await hass.async_block_till_done()
    room = state(hass, ROOM)
    assert room.state == "airing"
    assert room.attributes["remaining_minutes"] == 8
    await advance(hass, freezer, 8 * 60)
    assert state(hass, ROOM).state == "close"


async def test_the_house_settings_reach_the_rooms(hass: HomeAssistant, setup_house: Setup) -> None:
    options: dict[str, Any] = {
        **HOUSE_OPTIONS,
        "thresholds": {**HOUSE_OPTIONS["thresholds"], "rh_trigger": 70.0},
        "limits": {**HOUSE_OPTIONS["limits"], "below_5": 5},
    }
    await setup_house(house_entry(options=options))
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"
    set_air(hass, "kitchen", humidity=72.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "due"
    assert state(hass, ROOM).attributes["minutes"] == 5


async def test_house_settings_left_out_fall_back_to_the_defaults(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    options = {
        "outdoor_temperature": HOUSE_OPTIONS["outdoor_temperature"],
        "outdoor_humidity": HOUSE_OPTIONS["outdoor_humidity"],
    }
    await setup_house(house_entry(options=options))
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "due"
    assert state(hass, ROOM).attributes["minutes"] == 8


# --- sensors that fail --------------------------------------------------------------------------


async def test_a_room_without_values_is_unavailable(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house()
    hass.states.async_set("sensor.kitchen_humidity", "unavailable")
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "unavailable"
    assert state(hass, RISK).state == "unavailable"
    assert state(hass, DEW_POINT).state == "unavailable"
    assert state(hass, "sensor.hall_ventilation").state == "idle"
    set_air(hass, "kitchen", humidity=45.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"


async def test_a_sensor_that_reports_no_real_number_has_no_value(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house()
    for garbage in ("nan", "inf", "-inf"):
        hass.states.async_set("sensor.kitchen_temperature", garbage)
        await hass.async_block_till_done()
        assert state(hass, ROOM).state == "unavailable", garbage
        assert state(hass, DEW_POINT).state == "unavailable", garbage
    set_air(hass, "kitchen", humidity=45.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"


async def test_without_the_outdoor_sensor_every_room_is_unavailable(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house()
    hass.states.async_set("sensor.outdoor_humidity", "unknown")
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "unavailable"
    assert state(hass, "sensor.hall_ventilation").state == "unavailable"
    assert state(hass, COUNT).state == "0"


async def test_sources_that_do_not_exist_are_no_values(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    room = {
        **KITCHEN,
        "pairs": [{"temperature": "sensor.gone_temperature", "humidity": "sensor.gone_humidity"}],
        "contacts": [{"entity": "binary_sensor.gone", "door": False}],
    }
    await setup_house(house_entry({"Kitchen": room}))
    assert state(hass, ROOM).state == "unavailable"


async def test_a_quiet_room_keeps_its_state(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    await advance(hass, freezer, 3 * 3600)  # no report for hours
    assert state(hass, ROOM).state == "due"


async def test_values_that_went_stale_no_longer_say_when_the_room_will_be_dry(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    # A room that has learned a fast rate, on a day with a long limit (12 °C: 20 minutes).
    entry = house_entry({"Kitchen": KITCHEN})
    hass_storage[DOMAIN] = store_of({room_id(entry, "Kitchen"): stored_room()})
    await setup_house(entry)
    set_outdoor(hass, 12.0, 60.0)
    set_air(hass, "kitchen", humidity=60.5)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    opened = state(hass, ROOM)
    assert opened.attributes["waiting_for"] == "target"  # dry in eight minutes, by its rate
    assert opened.attributes["remaining_minutes"] == 8
    # Then the sensors say nothing for more than ten minutes. Their last word does not show
    # how dry the room has become, so it no longer predicts "eight minutes" from it: only the
    # limit is left to wait for.
    await advance(hass, freezer, 10 * 60 + 30)
    silent = state(hass, ROOM)
    assert silent.state == "airing"
    assert silent.attributes["waiting_for"] == "limit"
    assert silent.attributes["remaining_minutes"] == 10


# --- room temperature and several sensors -------------------------------------------------------


async def test_a_thermostat_gives_the_room_temperature(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    # The pane is estimated from the room's temperature: 26 °C behind the glass keep it above
    # the dew point of the air at the sensor, 19 °C do not.
    hass.states.async_set("climate.kitchen", "heat", {"current_temperature": 26.0})
    room = {**KITCHEN, "glass_factor": 0.5, "room_temperature": "climate.kitchen"}
    await setup_house(house_entry({"Kitchen": room}))
    set_outdoor(hass, -6.0, 80.0)
    set_air(hass, "kitchen", temperature=19.0, humidity=52.0)
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "off"
    hass.states.async_set("climate.kitchen", "heat", {"current_temperature": 19.0})
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "on"
    # a thermostat without a temperature falls back to the sensors
    hass.states.async_set("climate.kitchen", "heat", {"current_temperature": 26.0})
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "off"
    hass.states.async_set("climate.kitchen", "off", {})
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "on"


async def test_the_wettest_of_several_sensors_decides(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    room = {
        **KITCHEN,
        "pairs": [
            *KITCHEN["pairs"],
            {"temperature": "sensor.hall_temperature", "humidity": "sensor.hall_humidity"},
        ],
    }
    await setup_house(house_entry({"Kitchen": room}))
    assert state(hass, ROOM).state == "idle"
    set_air(hass, "hall", humidity=66.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "due"


async def test_a_contact_that_knows_tilted_tells_the_opening(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    room = {**KITCHEN, "contacts": [], "position_contact": "sensor.kitchen_handle"}
    hass.states.async_set("sensor.kitchen_handle", "closed")
    await setup_house(house_entry({"Kitchen": room}))
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "due"
    hass.states.async_set("sensor.kitchen_handle", "tilted")
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "airing"
    assert state(hass, ROOM).attributes["opening"] == "tilted"
    hass.states.async_set("sensor.kitchen_handle", "Open")
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "open"
    await advance(hass, freezer, 90)
    hass.states.async_set("sensor.kitchen_handle", "closed")
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"  # it just aired


# --- entities -----------------------------------------------------------------------------------


async def test_measurements_are_diagnostic_and_what_explains_a_recommendation_is_on(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    entry = await setup_house()
    registry = er.async_get(hass)
    kitchen = room_id(entry, "Kitchen")
    mine = {
        e.unique_id.removeprefix(f"{kitchen}_"): e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.config_subentry_id == kitchen
    }
    assert set(mine) == {
        "ventilation",
        "condensation_risk",
        "humidity",
        "absolute_humidity",
        "moisture_excess",
        "dew_point",
        "glass_temperature",
        "air_exchange_rate",
        "last_airing",
    }
    disabled = {key for key, e in mine.items() if e.disabled_by is not None}
    assert disabled == {"glass_temperature", "air_exchange_rate", "last_airing"}
    diagnostic = {key for key, e in mine.items() if e.entity_category is not None}
    assert diagnostic == set(mine) - {"ventilation", "condensation_risk"}


async def test_the_measurements_show_the_rooms_air(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    # 21 °C and 45 % inside, 0 °C and 80 % outside
    assert state(hass, "sensor.kitchen_ventilation_humidity").state == "45.0"
    assert state(hass, "sensor.kitchen_ventilation_absolute_humidity").state == "8.2"
    assert float(state(hass, "sensor.kitchen_ventilation_moisture_excess").state) == pytest.approx(
        4.35, abs=0.1
    )
    assert state(hass, DEW_POINT).state == "8.6"
    outdoor = state(hass, "sensor.ventilation_outdoor_absolute_humidity")
    assert outdoor.state == "3.9"
    # the outdoor value follows the outdoor sensors, whatever the rooms do
    hass.states.async_set("sensor.kitchen_humidity", "unavailable")
    hass.states.async_set("sensor.hall_humidity", "unavailable")
    set_outdoor(hass, 10.0, 70.0)
    await hass.async_block_till_done()
    assert state(hass, "sensor.ventilation_outdoor_absolute_humidity").state == "6.6"
    hass.states.async_set("sensor.outdoor_humidity", "unavailable")
    await hass.async_block_till_done()
    assert state(hass, "sensor.ventilation_outdoor_absolute_humidity").state == "unavailable"


async def test_the_disabled_sensors_work_once_enabled(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_house()
    registry = er.async_get(hass)
    disabled = [
        "sensor.kitchen_ventilation_glass_temperature",
        "sensor.kitchen_ventilation_air_exchange_rate",
        "sensor.kitchen_ventilation_last_airing",
    ]
    for entity_id in disabled:
        registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert state(hass, disabled[0]).state == "14.7"  # 0 °C outside, 21 °C inside, factor 0.7
    rate = state(hass, disabled[1])
    assert rate.state == "0.6"  # the seed: 0.01 per minute
    assert rate.attributes["windows"] == 1
    assert rate.attributes["open_rate"] == 0.6
    assert rate.attributes["tilted_rate"] == 0.1
    assert rate.attributes["covered_rate"] == 0.15
    assert rate.attributes["learned"] is False
    assert rate.attributes["sessions"] == 0
    assert rate.attributes["rebound"] is None
    assert rate.attributes["temperature_drop"] is None
    assert state(hass, disabled[2]).state == "unknown"

    # what a room learned stays readable while its sensors are gone
    hass.states.async_set("sensor.kitchen_humidity", "unavailable")
    await hass.async_block_till_done()
    assert state(hass, disabled[0]).state == "unavailable"
    assert state(hass, disabled[1]).state == "0.6"
    assert state(hass, disabled[2]).state == "unknown"


async def test_an_airing_shows_in_the_last_airing_and_the_rate(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_house()
    registry = er.async_get(hass)
    rate_id = "sensor.kitchen_ventilation_air_exchange_rate"
    last_id = "sensor.kitchen_ventilation_last_airing"
    for entity_id in (rate_id, last_id):
        registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    set_air(hass, "kitchen", excess=7.0)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    for minute in range(1, 6):
        await advance(hass, freezer, 60)
        set_air(hass, "kitchen", temperature=21.0 - 0.3 * minute, excess=7.0 * 0.94**minute)
        await hass.async_block_till_done()
    set_contact(hass, KITCHEN_WINDOW, is_open=False)
    await hass.async_block_till_done()
    await advance(hass, freezer, 150)

    last = state(hass, last_id)
    assert last.state != "unknown"
    assert last.attributes["duration"] == 5.0
    assert last.attributes["start_excess"] == 7.0
    assert last.attributes["end_excess"] == pytest.approx(5.1, abs=0.1)
    assert last.attributes["opening"] == "open"
    assert last.attributes["windows"] == 1
    assert last.attributes["rate"] == pytest.approx(3.6, abs=0.2)
    rate = state(hass, rate_id)
    assert float(rate.state) == pytest.approx(3.6, abs=0.2)
    assert rate.attributes["learned"] is True
    assert rate.attributes["sessions"] == 1
    assert rate.attributes["days"] == 1
    assert rate.attributes["temperature_drop"] == pytest.approx(1.5 / (5 * 21) * 60, abs=0.01)

    # half an hour later the moisture that came back is known
    await advance(hass, freezer, 31 * 60)
    set_air(hass, "kitchen", temperature=19.5, excess=5.8)
    await hass.async_block_till_done()
    assert state(hass, rate_id).attributes["rebound"] == pytest.approx(0.37, abs=0.05)


async def test_a_room_named_like_its_area_is_just_ventilation(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    area = ar.async_get(hass).async_create("Attic office")
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create(
        "sensor", "test", "attic_h", suggested_object_id="kitchen_humidity"
    )
    registry.async_update_entity(sensor.entity_id, area_id=area.id)
    entry = await setup_house(house_entry({"Attic office": KITCHEN}))
    assert state(hass, "sensor.attic_office_ventilation").state == "idle"
    assert hass.states.get("sensor.attic_office_ventilation_dew_point") is not None
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, room_id(entry, "Attic office")), entry.entry_id
    )
    assert device is not None
    assert device.name == "Ventilation"
    assert device.area_id == area.id


async def test_a_room_whose_sensor_sits_on_a_device_in_an_area_is_placed_there(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Nursery")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=source.entry_id, identifiers={("test", "thermostat")}
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    er.async_get(hass).async_get_or_create(
        "sensor", "test", "nursery_h", suggested_object_id="kitchen_humidity", device_id=device.id
    )
    await setup_house(house_entry({"Nursery": KITCHEN}))
    assert state(hass, "sensor.nursery_ventilation").state == "idle"


async def test_rooms_that_share_an_area_keep_their_names(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    area = ar.async_get(hass).async_create("Ground floor")
    registry = er.async_get(hass)
    for key in ("kitchen_humidity", "hall_humidity"):
        sensor = registry.async_get_or_create("sensor", "test", key, suggested_object_id=key)
        registry.async_update_entity(sensor.entity_id, area_id=area.id)
    await setup_house(house_entry({"Kitchen": KITCHEN, "Dining": HALL}))
    assert state(hass, "sensor.ground_floor_kitchen_ventilation").name == "Kitchen Ventilation"
    assert state(hass, "sensor.ground_floor_dining_ventilation").name == "Dining Ventilation"
    dew_point = state(hass, "sensor.ground_floor_dining_ventilation_dew_point")
    assert dew_point.name == "Dining Ventilation Dew point"


async def test_german_names(hass: HomeAssistant, setup_house: Setup) -> None:
    hass.config.language = "de"
    await setup_house()
    assert state(hass, "sensor.kitchen_luften").name == "Kitchen Lüften"
    assert state(hass, "sensor.kitchen_luften_taupunkt").name == "Kitchen Lüften Taupunkt"
    assert (
        state(hass, "binary_sensor.kitchen_luften_kondensationsrisiko").name
        == "Kitchen Lüften Kondensationsrisiko"
    )
    assert state(hass, "sensor.luften_raume_zu_luften").name == "Lüften Räume zu lüften"


# --- units, contacts that drop out, covers ------------------------------------------------------

COVERED_KITCHEN: dict[str, Any] = {
    **KITCHEN,
    "contacts": [{"entity": KITCHEN_WINDOW, "door": False, "cover": "cover.kitchen_shutter"}],
    "glass_factor": 0.5,
    "glass_factor_covered": 0.7,
}


async def test_fahrenheit_sensors_are_converted(hass: HomeAssistant, setup_house: Setup) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    await setup_house()
    fahrenheit = {"device_class": "temperature", "unit_of_measurement": "°F"}
    hass.states.async_set("sensor.outdoor_temperature", "32", fahrenheit)
    hass.states.async_set("sensor.kitchen_temperature", "69.8", fahrenheit)  # 21 °C
    hass.states.async_set("sensor.kitchen_humidity", "63", {"device_class": "humidity"})
    await hass.async_block_till_done()
    room = state(hass, ROOM)
    assert room.state == "due"
    assert room.attributes["minutes"] == 8  # the limit at 0 °C, not at "32 °C"
    # 21 °C and 63 % have a dew point of 13.7 °C; Home Assistant shows it in °F
    dew_point = state(hass, DEW_POINT)
    assert dew_point.attributes["unit_of_measurement"] == "°F"
    assert float(dew_point.state) == pytest.approx(56.7, abs=0.2)


async def test_a_thermostat_reports_in_the_systems_unit(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    hass.states.async_set("climate.kitchen", "heat", {"current_temperature": 78.8})  # 26 °C
    room = {**KITCHEN, "glass_factor": 0.5, "room_temperature": "climate.kitchen"}
    await setup_house(house_entry({"Kitchen": room}))
    set_outdoor(hass, -6.0, 80.0)
    set_air(hass, "kitchen", temperature=19.0, humidity=52.0)
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "off"
    hass.states.async_set("climate.kitchen", "heat", {"current_temperature": 66.2})  # 19 °C
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "on"


async def test_a_contact_that_drops_out_does_not_close_the_window(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_air(hass, "kitchen", excess=7.3)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 4 * 60)
    assert state(hass, ROOM).attributes["remaining_minutes"] == 4
    for gone in ("unavailable", "unknown"):
        hass.states.async_set(KITCHEN_WINDOW, gone)
        await advance(hass, freezer, 60)
        assert state(hass, ROOM).state == "airing", gone
    set_contact(hass, KITCHEN_WINDOW, is_open=True)  # back, and still open
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["remaining_minutes"] == 2  # the same airing
    set_contact(hass, KITCHEN_WINDOW, is_open=False)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"


async def test_a_contact_that_stays_away_is_closed_after_an_hour(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_outdoor(hass, 18.0, 60.0)  # mild: an open window is just "open", for as long as it is
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    hass.states.async_set(KITCHEN_WINDOW, "unavailable")  # its battery died; someone closed it
    await advance(hass, freezer, 59 * 60)
    assert state(hass, ROOM).state == "open"
    await advance(hass, freezer, 2 * 60)
    assert state(hass, ROOM).state == "idle"


async def test_a_cover_that_stays_away_no_longer_shields_its_window(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set("cover.kitchen_shutter", "closed", {"current_position": 0})
    await setup_house(house_entry({"Kitchen": COVERED_KITCHEN}))
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    hass.states.async_set("cover.kitchen_shutter", "unavailable", {})
    await advance(hass, freezer, 30 * 60)
    assert state(hass, ROOM).attributes["opening"] == "covered"
    await advance(hass, freezer, 31 * 60)
    assert state(hass, ROOM).attributes["opening"] == "unknown"


async def test_a_contact_that_is_removed_counts_as_closed(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house()
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "open"
    hass.states.async_remove(KITCHEN_WINDOW)
    await hass.async_block_till_done()
    assert state(hass, ROOM).state == "idle"


async def test_a_window_behind_a_closed_cover_is_a_covered_airing(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    hass.states.async_set("cover.kitchen_shutter", "closed", {"current_position": 0})
    await setup_house(house_entry({"Kitchen": COVERED_KITCHEN}))
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "covered"
    # nearly closed still shields the window; half open does not
    hass.states.async_set("cover.kitchen_shutter", "open", {"current_position": 15})
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "covered"
    hass.states.async_set("cover.kitchen_shutter", "open", {"current_position": 50})
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "unknown"
    # a cover without a position is closed or not; one that drops out stays as it was
    hass.states.async_set("cover.kitchen_shutter", "closed", {})
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "covered"
    hass.states.async_set("cover.kitchen_shutter", "unavailable", {})
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "covered"
    hass.states.async_set("cover.kitchen_shutter", "open", {})
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "unknown"
    hass.states.async_remove("cover.kitchen_shutter")
    await hass.async_block_till_done()
    assert state(hass, ROOM).attributes["opening"] == "unknown"


async def test_closed_covers_keep_the_pane_warmer(hass: HomeAssistant, setup_house: Setup) -> None:
    hass.states.async_set("cover.kitchen_shutter", "open", {"current_position": 100})
    await setup_house(house_entry({"Kitchen": COVERED_KITCHEN}))
    set_outdoor(hass, -6.0, 80.0)
    set_air(hass, "kitchen", humidity=52.0)
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "on"
    hass.states.async_set("cover.kitchen_shutter", "closed", {"current_position": 0})
    await hass.async_block_till_done()
    assert state(hass, RISK).state == "off"


async def test_an_evaluation_that_changes_nothing_writes_no_state(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    written = state(hass, ROOM).last_reported
    await advance(hass, freezer, 20 * 60)  # the room looks again every five minutes
    set_air(hass, "kitchen", humidity=45.4)  # and with every report
    await hass.async_block_till_done()
    assert state(hass, ROOM).last_reported == written
    assert state(hass, RISK).last_reported == written
    assert state(hass, COUNT).last_reported == written
    assert state(hass, DEW_POINT).last_reported > written  # 8.6 → 8.7 °C
