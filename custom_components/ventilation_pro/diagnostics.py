"""Diagnostics: what every room is set up with, what it knows and what it concluded last."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import VentilationConfigEntry
from .const import SUBENTRY_ROOM


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: VentilationConfigEntry
) -> dict[str, Any]:
    """Return the house settings and, per room, its settings, stored state and last evaluation.

    This is a file the user downloads; nothing is sent anywhere. It contains entity ids and
    room names, as every diagnostics download does.
    """
    data = entry.runtime_data
    rooms = []
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_ROOM:
            continue
        room = data.rooms[subentry_id]
        rooms.append(
            {
                "name": subentry.title,
                "settings": dict(subentry.data),
                "windows": room.windows,
                "stored": data.store.room(subentry_id),
                "evaluation": asdict(room.evaluation) if room.evaluation else None,
            }
        )
    return {"house": dict(entry.options), "rooms": rooms}
