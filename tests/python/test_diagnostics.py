"""Diagnostics: the download says what every room is set up with, knows and concluded."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import JSONEncoder

from custom_components.ventilation_pro.diagnostics import async_get_config_entry_diagnostics
from tests.python.conftest import HOUSE_OPTIONS, KITCHEN, Setup, set_air


async def test_diagnostics_hold_settings_state_and_the_last_evaluation(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    entry = await setup_house()
    set_air(hass, "kitchen", humidity=63.0)
    hass.states.async_set("sensor.hall_humidity", "unavailable")
    await hass.async_block_till_done()
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    json.dumps(diagnostics, cls=JSONEncoder)  # what Home Assistant writes into the download
    assert diagnostics["house"] == HOUSE_OPTIONS
    kitchen, hall = diagnostics["rooms"]
    assert kitchen["name"] == "Kitchen"
    assert kitchen["settings"] == KITCHEN
    assert kitchen["windows"] == 1
    assert kitchen["stored"]["learned"]["rates"] == {}
    assert kitchen["evaluation"]["state"] == "due"
    assert kitchen["evaluation"]["climate"]["humidity"] == 63.0
    assert hall["evaluation"] is None  # no values, nothing concluded
