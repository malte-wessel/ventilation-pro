"""Reading Home Assistant states: numbers, openings of contacts, and whether a cover is closed."""

from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import Any

from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfTemperature
from homeassistant.util.unit_conversion import TemperatureConverter

from .engine.model import Opening

_POSITIONS = {"open": Opening.OPEN, "tilted": Opening.TILTED}
# A cover open up to this many per cent still shields the window behind it.
COVER_CLOSED_BELOW = 20
_OTHER_TEMPERATURE_UNITS = (UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.KELVIN)


def is_known(state: str) -> bool:
    """Return whether a state says something: an unavailable entity gives no information."""
    return state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def number_of(
    entity_id: str, state: str, attributes: Mapping[str, Any], unit: str | None = None
) -> float | None:
    """Return the number an entity reports; a climate's is its current temperature.

    The engine works in °C: a temperature in `unit` °F or K is converted.
    """
    raw = attributes.get("current_temperature") if entity_id.startswith("climate.") else state
    try:
        value = float(raw)  # type: ignore[arg-type]
    except TypeError, ValueError:
        return None  # unknown, unavailable, or not a number
    if not isfinite(value):
        return None  # some integrations report "nan"
    if unit in _OTHER_TEMPERATURE_UNITS:
        return TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
    return value


def opening_of(state: str, *, tilts: bool) -> Opening | None:
    """Return how far a contact is open; None when closed.

    A plain contact is open or not (Opening.UNKNOWN: open, however far). One that tells tilted
    from open reports the states "tilted" and "open".
    """
    if tilts:
        return _POSITIONS.get(state.lower())
    return Opening.UNKNOWN if state == STATE_ON else None


def cover_closed(state: str, attributes: Mapping[str, Any]) -> bool:
    """Return whether a cover shields its window: closed, or nearly so by its position."""
    position = attributes.get("current_position")
    if isinstance(position, (int, float)):
        return position <= COVER_CLOSED_BELOW
    return state == "closed"
