"""Learning from the recorder: a new room starts with rates from its past airings, not seeds."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.recorder import history
from homeassistant.const import (
    COMPRESSED_STATE_ATTRIBUTES,
    COMPRESSED_STATE_LAST_UPDATED,
    COMPRESSED_STATE_STATE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util

from .const import HISTORY
from .engine.model import Learned, Opening, RoomConfig
from .engine.replay import Event, Layout, replay
from .values import number_of, opening_of


def _events(rows: dict[str, list[Any]], layout: Layout) -> list[Event]:
    """Turn recorded states (compressed format) into the engine's events."""
    events: list[Event] = []
    openings = set(layout.openings)
    for entity_id, states in rows.items():
        for row in states:
            at = dt_util.utc_from_timestamp(row[COMPRESSED_STATE_LAST_UPDATED])
            state = row[COMPRESSED_STATE_STATE]
            value: float | Opening | None
            if entity_id in openings:
                value = opening_of(entity_id, state, tilts=entity_id == layout.position)
            else:
                value = number_of(entity_id, state, row.get(COMPRESSED_STATE_ATTRIBUTES) or {})
            events.append(Event(at, entity_id, value))
    return events


async def async_learn_from_history(
    hass: HomeAssistant, config: RoomConfig, layout: Layout, now: datetime
) -> Learned | None:
    """Replay the room's recorded sources; None without a recorder."""
    if "recorder" not in hass.config.components:
        return None
    recorder = get_instance(hass)
    start = now - HISTORY

    def fetch(entity_ids: list[str], *, attributes: bool) -> dict[str, list[Any]]:
        if not entity_ids:
            return {}
        return history.get_significant_states(
            hass,
            start,
            now,
            entity_ids,
            # The state at the start says what the sensors read before their first change.
            include_start_time_state=True,
            significant_changes_only=False,
            no_attributes=not attributes,
            compressed_state_format=True,  # plain dicts instead of State objects
        )

    # A climate entity reports the room temperature as an attribute; everything else as its state.
    with_attributes = [e for e in layout.numbers if e.startswith("climate.")]
    plain = [e for e in (*layout.numbers, *layout.openings) if e not in with_attributes]
    rows = await recorder.async_add_executor_job(lambda: fetch(plain, attributes=False))
    rows |= await recorder.async_add_executor_job(lambda: fetch(with_attributes, attributes=True))
    events = _events(rows, layout)
    return await hass.async_add_executor_job(replay, config, layout, events, now)
