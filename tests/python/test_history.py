"""A new room learns from the recorder's history; the relearn action does it again."""

from __future__ import annotations

from datetime import timedelta
from math import exp, sqrt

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
from tests.python.conftest import (
    FRONT_DOOR,
    KITCHEN,
    KITCHEN_WINDOW,
    Setup,
    house_entry,
    set_air,
    set_contact,
    set_outdoor,
)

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
