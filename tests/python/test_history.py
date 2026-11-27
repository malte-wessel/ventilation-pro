"""A new room learns from the recorder's history; the relearn action does it again."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import exp, sqrt
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder.core import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.ventilation_pro.const import DOMAIN
from custom_components.ventilation_pro.engine.model import Opening
from custom_components.ventilation_pro.engine.replay import Layout, Source
from custom_components.ventilation_pro.history import _events
from tests.python.conftest import (
    FRONT_DOOR,
    KITCHEN,
    KITCHEN_WINDOW,
    Setup,
    house_entry,
    room_id,
    set_air,
    set_contact,
    set_outdoor,
)
from tests.python.test_lifecycle import store_of, stored_room

START = datetime(2026, 1, 10, 8, 0, tzinfo=UTC)
RATE = "sensor.kitchen_ventilation_air_exchange_rate"
# 7.0 g/m³ decaying by this per minute, at 21 K: the normalised rate per hour
DECAY = 0.06
PER_HOUR = DECAY * sqrt(20 / 21) * 60


@pytest.fixture(autouse=True)
def _enable_custom_integrations(
    recorder_mock: Recorder,  # the recorder must start before hass
    enable_custom_integrations: None,
) -> None:
    """Load custom_components/ with a recorder running."""


async def record_airing(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, contact: str = KITCHEN_WINDOW
) -> None:
    """Let the recorder see a five-minute airing of the kitchen, an hour ago."""
    freezer.tick(timedelta(hours=-1))
    set_outdoor(hass)
    set_contact(hass, contact, is_open=False)
    set_air(hass, "kitchen", excess=7.0)
    hass.states.async_set("climate.kitchen", "heat", {"current_temperature": 21.0})
    freezer.tick(60)
    set_contact(hass, contact, is_open=True)
    for minute in range(1, 6):
        freezer.tick(60)
        set_air(hass, "kitchen", excess=7.0 * exp(-DECAY * minute))
    set_contact(hass, contact, is_open=False)
    freezer.tick(180)
    set_air(hass, "kitchen", excess=7.0 * exp(-DECAY * 5) + 0.1)
    freezer.tick(timedelta(minutes=51))
    await async_wait_recording_done(hass)


async def rate(hass: HomeAssistant, entry: MockConfigEntry) -> tuple[float, bool]:
    """The kitchen's air exchange rate per hour, and whether it is learned (not the seed)."""
    er.async_get(hass).async_update_entity(RATE, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(RATE)
    assert state is not None
    return float(state.state), state.attributes["learned"]


async def test_a_new_room_learns_from_its_recorded_airings(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await record_airing(hass, freezer)
    entry = await setup_house(house_entry({"Kitchen": KITCHEN}))
    value, learned = await rate(hass, entry)
    assert learned
    assert value == pytest.approx(PER_HOUR, rel=0.03)


async def test_a_thermostat_is_read_from_the_history_too(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await record_airing(hass, freezer)
    room = {**KITCHEN, "room_temperature": "climate.kitchen"}
    entry = await setup_house(house_entry({"Kitchen": room}))
    value, learned = await rate(hass, entry)
    assert learned
    assert value == pytest.approx(PER_HOUR, rel=0.03)


async def test_a_room_without_contacts_has_nothing_to_learn_from(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await record_airing(hass, freezer)
    entry = await setup_house(house_entry({"Kitchen": {**KITCHEN, "contacts": []}}))
    assert await rate(hass, entry) == (0.6, False)


async def test_a_recorded_door_passing_teaches_nothing(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await record_airing(hass, freezer, contact=FRONT_DOOR)
    room = {**KITCHEN, "contacts": [{"entity": FRONT_DOOR, "door": True}]}
    entry = await setup_house(house_entry({"Kitchen": room}))
    # five minutes is exactly when a door starts to count
    assert (await rate(hass, entry))[1]
    room = {**KITCHEN, "contacts": [{"entity": KITCHEN_WINDOW, "door": False}]}
    assert await hass.config_entries.async_remove(entry.entry_id)
    entry = await setup_house(house_entry({"Kitchen": room}))
    assert await rate(hass, entry) == (0.6, False)  # that window never opened


async def test_history_is_read_once_and_again_on_request(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await record_airing(hass, freezer)
    entry = await setup_house(house_entry({"Kitchen": KITCHEN}))
    assert (await rate(hass, entry))[1]

    await hass.services.async_call(DOMAIN, "reset_learning", {}, blocking=True)
    assert hass.states.get(RATE).state == "0.6"  # type: ignore[union-attr]
    assert await rate(hass, entry) == (0.6, False)  # a reload does not read the history again

    await hass.services.async_call(DOMAIN, "relearn_from_history", {}, blocking=True)
    state = hass.states.get(RATE)
    assert state is not None
    assert float(state.state) == pytest.approx(PER_HOUR, rel=0.03)
    assert state.attributes["learned"] is True


async def test_relearning_from_a_history_that_teaches_nothing_keeps_what_the_room_knows(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = house_entry({"Kitchen": KITCHEN})
    hass_storage[DOMAIN] = store_of({room_id(entry, "Kitchen"): stored_room()})
    await setup_house(entry)
    await async_wait_recording_done(hass)  # a recorder with states, but no airing
    await hass.services.async_call(DOMAIN, "relearn_from_history", {}, blocking=True)
    assert await rate(hass, entry) == (3.6, True)  # the 0.06 per minute it had learned


async def test_a_recorded_cover_makes_the_airing_a_covered_one(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    freezer.tick(timedelta(hours=-2))
    hass.states.async_set("cover.kitchen_shutter", "closed", {"current_position": 0})
    freezer.tick(timedelta(hours=1))
    await record_airing(hass, freezer)
    room = {
        **KITCHEN,
        "contacts": [{"entity": KITCHEN_WINDOW, "door": False, "cover": "cover.kitchen_shutter"}],
    }
    entry = await setup_house(house_entry({"Kitchen": room}))
    await rate(hass, entry)
    state = hass.states.get(RATE)
    assert state is not None
    assert state.attributes["learned"] is True
    assert state.attributes["covered_rate"] == pytest.approx(PER_HOUR, rel=0.03)
    # with the cover up the room expects to be faster by the usual factor
    assert state.attributes["open_rate"] == pytest.approx(4 * PER_HOUR, rel=0.03)


async def test_recorded_fahrenheit_is_converted(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await record_airing(hass, freezer)
    entry = await setup_house(house_entry({"Kitchen": KITCHEN}))
    celsius, _ = await rate(hass, entry)
    # The same history read as if its sensors reported °F: 21 "°F" is far below freezing, and
    # so is the "outdoor" 0 – a different temperature difference, a different normalised rate.
    for entity_id in ("sensor.kitchen_temperature", "sensor.outdoor_temperature"):
        now = hass.states.get(entity_id)
        assert now is not None
        hass.states.async_set(entity_id, now.state, {**now.attributes, "unit_of_measurement": "°F"})
    await hass.services.async_call(DOMAIN, "reset_learning", {}, blocking=True)
    await hass.services.async_call(DOMAIN, "relearn_from_history", {}, blocking=True)
    state = hass.states.get(RATE)
    assert state is not None
    assert float(state.state) != pytest.approx(celsius, rel=0.05)


def test_a_recorded_contact_that_stays_away_is_closed_after_an_hour() -> None:
    def row(minute: float, state: str) -> dict[str, Any]:
        return {"s": state, "lu": (START + timedelta(minutes=minute)).timestamp()}

    layout = Layout(
        pairs=(("sensor.t", "sensor.h"),),
        outdoor_temperature="sensor.out_t",
        outdoor_humidity="sensor.out_h",
        contacts=(Source("binary_sensor.window", cover="cover.shutter"),),
    )
    rows = {
        # open, a short drop-out, then gone for hours with the window long since closed
        "binary_sensor.window": [
            row(0, "on"),
            row(10, "unavailable"),
            row(20, "on"),
            row(30, "unavailable"),
            row(400, "off"),
        ],
        "cover.shutter": [row(0, "closed"), row(5, "unknown")],  # and never heard of again
        "sensor.t": [row(0, "69.8"), row(1, "unavailable")],
    }
    now = START + timedelta(minutes=500)
    events = _events(rows, layout, {"sensor.t": "°F"}, now)
    window = [(e.at, e.value) for e in events if e.key == "binary_sensor.window"]
    assert window == [
        (START, Opening.UNKNOWN),
        (START + timedelta(minutes=20), Opening.UNKNOWN),
        (START + timedelta(minutes=90), None),  # an hour after it went away
        (START + timedelta(minutes=400), None),
    ]
    shutter = [(e.at, e.value) for e in events if e.key == "cover.shutter"]
    assert shutter == [(START, True), (START + timedelta(minutes=65), False)]
    numbers = [e.value for e in events if e.key == "sensor.t"]
    assert numbers == [pytest.approx(21.0), None]
