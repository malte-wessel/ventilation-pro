"""Shared pytest fixtures: a house with two rooms whose sensors the tests set by hand."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ventilation_pro.const import DOMAIN, SUBENTRY_ROOM, TITLE
from custom_components.ventilation_pro.engine.psychro import absolute_humidity

OUTDOOR_TEMPERATURE = "sensor.outdoor_temperature"
OUTDOOR_HUMIDITY = "sensor.outdoor_humidity"
KITCHEN_WINDOW = "binary_sensor.kitchen_window"
FRONT_DOOR = "binary_sensor.front_door"

HOUSE_OPTIONS: dict[str, Any] = {
    "outdoor_temperature": OUTDOOR_TEMPERATURE,
    "outdoor_humidity": OUTDOOR_HUMIDITY,
    "thresholds": {"rh_trigger": 60.0, "rh_target": 55.0, "delta_min": 1.5, "dew_margin": 1.0},
    "limits": {
        "below_0": 6,
        "below_5": 8,
        "below_10": 12,
        "above_10": 20,
        "open_threshold": 15.0,
        "max_drop": 1.5,
    },
}
KITCHEN: dict[str, Any] = {
    "pairs": [{"temperature": "sensor.kitchen_temperature", "humidity": "sensor.kitchen_humidity"}],
    "contacts": [{"entity": KITCHEN_WINDOW, "door": False}],
    "glass_factor": 0.7,
}
HALL: dict[str, Any] = {
    "pairs": [{"temperature": "sensor.hall_temperature", "humidity": "sensor.hall_humidity"}],
    "contacts": [{"entity": FRONT_DOOR, "door": True}],
    "glass_factor": 0.7,
}

type Setup = Callable[..., Awaitable[MockConfigEntry]]


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ for every test."""


def house_entry(
    rooms: dict[str, dict[str, Any]] | None = None, options: dict[str, Any] | None = None
) -> MockConfigEntry:
    """The house entry with the given rooms (title → subentry data) and house options."""
    rooms = {"Kitchen": KITCHEN, "Hall": HALL} if rooms is None else rooms
    return MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        options=HOUSE_OPTIONS if options is None else options,
        subentries_data=[
            ConfigSubentryData(data=data, subentry_type=SUBENTRY_ROOM, title=title, unique_id=None)
            for title, data in rooms.items()
        ],
    )


def room_id(entry: MockConfigEntry, title: str) -> str:
    """The subentry id of a room."""
    return str(next(s.subentry_id for s in entry.subentries.values() if s.title == title))


def set_air(
    hass: HomeAssistant,
    room: str = "kitchen",
    *,
    temperature: float = 21.0,
    humidity: float | None = None,
    excess: float | None = None,
) -> None:
    """Report a room's temperature and humidity; `excess` is in g/m³ above the outdoor air."""
    if excess is not None:
        outdoor = absolute_humidity(
            float(hass.states.get(OUTDOOR_TEMPERATURE).state),  # type: ignore[union-attr]
            float(hass.states.get(OUTDOOR_HUMIDITY).state),  # type: ignore[union-attr]
        )
        humidity = round(100 * (outdoor + excess) / absolute_humidity(temperature, 100), 2)
    hass.states.async_set(
        f"sensor.{room}_temperature",
        str(temperature),
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    hass.states.async_set(
        f"sensor.{room}_humidity",
        str(50.0 if humidity is None else humidity),
        {"device_class": "humidity", "unit_of_measurement": "%"},
    )


def set_outdoor(hass: HomeAssistant, temperature: float = 0.0, humidity: float = 80.0) -> None:
    """Report the outdoor air."""
    hass.states.async_set(OUTDOOR_TEMPERATURE, str(temperature), {"device_class": "temperature"})
    hass.states.async_set(OUTDOOR_HUMIDITY, str(humidity), {"device_class": "humidity"})


def set_contact(hass: HomeAssistant, entity_id: str, *, is_open: bool) -> None:
    """Open or close a window or door contact."""
    hass.states.async_set(entity_id, "on" if is_open else "off", {"device_class": "window"})


async def advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float) -> None:
    """Let time pass."""
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def setup_house(hass: HomeAssistant) -> Setup:
    """Set up the house with dry rooms and everything closed; returns the entry."""

    async def _setup(entry: MockConfigEntry | None = None) -> MockConfigEntry:
        set_outdoor(hass)
        set_air(hass, "kitchen", humidity=45.0)
        set_air(hass, "hall", humidity=45.0)
        set_contact(hass, KITCHEN_WINDOW, is_open=False)
        set_contact(hass, FRONT_DOOR, is_open=False)
        entry = entry or house_entry()
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        return entry

    return _setup


def stored_room(**overrides: Any) -> dict[str, Any]:
    """A stored room that has learned a fast rate with one window open."""
    nothing = {"rate": 0.0, "sessions": 0}
    learned = {
        "rates": {
            "1": {"open": {"rate": 0.06, "sessions": 3}, "tilted": nothing, "covered": nothing}
        },
        "rebound": 0.2,
        "drop": None,
        "days": 2,
        "last_day": "2026-01-09",
        "last": None,
    }
    room: dict[str, Any] = {
        "replayed": True,
        "learned": learned,
        "session": None,
        "rebound": None,
        "closed_at": None,
        "humid": False,
        "condensing": False,
        "helps": False,
        "openings": {},
        "closed_covers": [],
    }
    return {**room, **overrides}


def store_of(rooms: dict[str, dict[str, Any]], *, minor: int = 3) -> dict[str, Any]:
    """The store file with these rooms."""
    data = {"rooms": rooms, "saved_at": None}
    return {"version": 1, "minor_version": minor, "key": DOMAIN, "data": data}
