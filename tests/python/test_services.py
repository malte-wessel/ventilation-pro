"""The actions: forget what rooms learned, for all rooms or the chosen ones."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ventilation_pro.const import DOMAIN
from tests.python.conftest import Setup, house_entry, room_id, set_air
from tests.python.test_lifecycle import stored_room


async def learned_house(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> MockConfigEntry:
    """A house whose two rooms have learned a fast rate, both humid."""
    entry = house_entry()
    hass_storage[DOMAIN] = {
        "version": 1,
        "minor_version": 1,
        "key": DOMAIN,
        "data": {
            "rooms": {
                room_id(entry, "Kitchen"): stored_room(),
                room_id(entry, "Hall"): stored_room(),
            }
        },
    }
    await setup_house(entry)
    set_air(hass, "kitchen", humidity=63.0)
    set_air(hass, "hall", humidity=63.0)
    await hass.async_block_till_done()
    return entry


def minutes(hass: HomeAssistant) -> tuple[int, int]:
    """The recommended minutes of kitchen and hall: 5 with the learned rate, 8 with the seed."""
    kitchen = hass.states.get("sensor.kitchen_ventilation")
    hall = hass.states.get("sensor.hall_ventilation")
    assert kitchen is not None
    assert hall is not None
    return kitchen.attributes["minutes"], hall.attributes["minutes"]


async def test_reset_learning_of_all_rooms(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    await learned_house(hass, setup_house, hass_storage)
    assert minutes(hass) == (5, 5)
    await hass.services.async_call(DOMAIN, "reset_learning", {}, blocking=True)
    assert minutes(hass) == (8, 8)


async def test_reset_learning_of_one_room(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = await learned_house(hass, setup_house, hass_storage)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, room_id(entry, "Hall")), entry.entry_id
    )
    assert device is not None
    await hass.services.async_call(
        DOMAIN, "reset_learning", {"device_id": device.id}, blocking=True
    )
    assert minutes(hass) == (5, 8)


async def test_a_device_that_is_no_room_is_refused(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = await learned_house(hass, setup_house, hass_storage)
    house = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert house is not None
    for device_id in (house.id, "no_such_device"):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, "reset_learning", {"device_id": [device_id]}, blocking=True
            )
    assert minutes(hass) == (5, 5)


async def test_the_actions_need_the_loaded_integration(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    entry = await setup_house()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "reset_learning", {}, blocking=True)
    assert await hass.config_entries.async_remove(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "relearn_from_history", {}, blocking=True)


async def test_relearning_without_a_recorder_keeps_what_rooms_know(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    await learned_house(hass, setup_house, hass_storage)
    await hass.services.async_call(DOMAIN, "relearn_from_history", {}, blocking=True)
    assert minutes(hass) == (5, 5)
