"""Stored rooms: every part of a room's state survives the way to disk and back."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.ventilation_pro.const import DOMAIN
from custom_components.ventilation_pro.engine.model import (
    Airing,
    Cluster,
    Learned,
    Opening,
    Rebound,
    RoomState,
    Sample,
    Session,
)
from custom_components.ventilation_pro.store import (
    VentilationStore,
    state_from_dict,
    state_to_dict,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "storage"
T0 = datetime(2026, 1, 10, 8, 0, tzinfo=UTC)


async def test_a_1_1_store_loads_and_drops_rooms_that_are_gone(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[DOMAIN] = json.loads((FIXTURES / "v1_1.json").read_text())
    store = VentilationStore(hass)
    await store.async_load({"room_a"})
    assert store.room("room_gone") is None
    assert set(hass_storage[DOMAIN]["data"]["rooms"]) == {"room_a"}
    stored = store.room("room_a")
    assert stored is not None
    assert stored["replayed"] is True
    state = state_from_dict(stored)
    assert state.learned.open == Cluster(0.05, 4)
    assert state.learned.tilted == Cluster(0.006, 2)
    assert state.learned.rebound == 0.32
    assert state.learned.drop == 0.012
    assert state.learned.days == 3
    assert state.learned.last is not None
    assert state.learned.last.opening is Opening.OPEN
    assert state.session is not None
    assert state.session.opened_at == T0
    assert state.session.start is not None
    assert state.session.start.excess == 7.1
    assert len(state.session.samples) == 1
    assert state.rebound == Rebound(datetime(2026, 1, 9, 7, 35, tzinfo=UTC), 7.0, 5.2)
    assert state.closed_at == datetime(2026, 1, 9, 7, 35, tzinfo=UTC)


async def test_a_room_that_is_new_has_nothing_stored(hass: HomeAssistant) -> None:
    store = VentilationStore(hass)
    await store.async_load({"room_a"})
    assert store.room("room_a") is None
    assert state_from_dict(None) == RoomState()


def test_a_state_survives_the_round_trip() -> None:
    sample = Sample(T0, 7.0, 21.0, -1.5, fresh=True)
    state = RoomState(
        learned=Learned(
            open=Cluster(0.04, 2),
            tilted=Cluster(0.007, 1),
            rebound=0.3,
            drop=0.01,
            days=2,
            last_day="2026-01-10",
            last=Airing(T0, 6.5, 7.0, 5.0, 0.05, Opening.TILTED),
        ),
        session=Session(
            opened_at=T0,
            start=sample,
            door_only=True,
            stretch_at=None,
            open_time=timedelta(seconds=75),
            closed_at=T0 + timedelta(seconds=75),
            samples=[sample, Sample(T0 + timedelta(minutes=1), 6.5, 20.5, -1.5, fresh=False)],
            position=Opening.TILTED,
            mixed=True,
            done_at=T0 + timedelta(seconds=60),
        ),
        rebound=Rebound(T0, 7.0, 5.0),
        closed_at=T0,
    )
    stored = state_to_dict(state, replayed=True)
    assert json.loads(json.dumps(stored)) == stored  # plain JSON
    assert state_from_dict(stored) == state


def test_a_fresh_state_survives_the_round_trip() -> None:
    stored = state_to_dict(RoomState(), replayed=False)
    assert stored["replayed"] is False
    assert stored["session"] is None
    assert state_from_dict(stored) == RoomState()
    # a session of a room that had no values when its window opened
    state = RoomState(session=Session(opened_at=T0, start=None, door_only=False, stretch_at=T0))
    assert state_from_dict(state_to_dict(state, replayed=False)) == state
