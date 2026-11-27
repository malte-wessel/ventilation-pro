"""Reading Home Assistant states: numbers from sensors and climates, openings from contacts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.const import STATE_ON

from .engine.model import Opening

_POSITIONS = {"open": Opening.OPEN, "tilted": Opening.TILTED}


def number_of(entity_id: str, state: str, attributes: Mapping[str, Any]) -> float | None:
    """Return the number an entity reports; a climate's is its current temperature."""
    raw = attributes.get("current_temperature") if entity_id.startswith("climate.") else state
    try:
        return float(raw)  # type: ignore[arg-type]
    except TypeError, ValueError:
        return None  # unknown, unavailable, or not a number


def opening_of(entity_id: str, state: str, *, tilts: bool) -> Opening | None:
    """Return how far a contact is open; None when closed or without a state.

    A plain contact is open or not (Opening.UNKNOWN: open, however far). One that tells tilted
    from open reports the states "tilted" and "open".
    """
    if tilts:
        return _POSITIONS.get(state.lower())
    return Opening.UNKNOWN if state == STATE_ON else None
