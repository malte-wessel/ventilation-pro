"""Stored rooms: every part of a room's state survives the way to disk and back, and upgrades."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest

from custom_components.ventilation_pro.const import DOMAIN
from custom_components.ventilation_pro.engine.model import (
    Airing,
    Climate,
    Cluster,
    Learned,
    Opening,
    Rates,
    Rebound,
    RoomState,
    Sample,
    Session,
)
from custom_components.ventilation_pro.store import (
    VentilationStore,
    room_to_dict,
    state_from_dict,
    structure,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "storage"
T0 = datetime(2026, 1, 10, 8, 0, tzinfo=UTC)
START = Climate(T0, 21.0, 62.0, 11.4, 13.4, -1.5, 3.5, fresh=True)


def stored(state: RoomState, **kwargs: Any) -> Any:
    options: dict[str, Any] = {"replayed": True, "openings": {}, "closed_covers": set()}
    return room_to_dict(state, **{**options, **kwargs})


async def test_a_1_3_store_loads_and_drops_rooms_that_are_gone(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-01-10T08:03:00+00:00")
    hass_storage[DOMAIN] = json.loads((FIXTURES / "v1_3.json").read_text())
    store = VentilationStore(hass)
    await store.async_load({"room_a"})
    assert store.downtime == timedelta(minutes=1)
    assert store.room("room_gone") is None
    assert set(hass_storage[DOMAIN]["data"]["rooms"]) == {"room_a"}
    room = store.room("room_a")
    assert room is not None
    assert room["replayed"] is True
    assert room["openings"] == {"binary_sensor.room_a_window": "unknown"}
    assert room["closed_covers"] == ["cover.room_a_shutter"]
    state = state_from_dict(room)
    assert state.learned.rates[1] == Rates(Cluster(0.03, 4), Cluster(0.006, 2), Cluster())
    assert state.learned.rates[2].open == Cluster(0.07, 3)
    assert state.learned.rates[2].covered == Cluster(0.012, 1)
    assert state.learned.rebound == 0.32
    assert state.learned.drop == 0.012
    assert state.learned.days == 5
    assert state.learned.last is not None
    assert state.learned.last.windows == 2
    assert (state.humid, state.condensing, state.helps) == (True, False, True)
    session = state.session
    assert session is not None
    assert session.opened_at == T0
    assert session.start is not None
    assert session.start.humidity == 62.0
    assert session.count == 2
    assert session.seconds == {(2, False): 60.0}
    assert len(session.samples) == 1
    assert session.needed_at == T0 + timedelta(minutes=4)  # it turned humid while open
    assert session.peak == Sample(T0 + timedelta(minutes=5), 8.7, 20.4, fresh=True)
    assert session.settled
    assert session.judged
    assert state.rebound == Rebound(datetime(2026, 1, 9, 7, 35, tzinfo=UTC), 7.0, 5.2)
    assert state.closed_at == datetime(2026, 1, 9, 7, 35, tzinfo=UTC)


async def test_a_1_2_store_is_migrated(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    hass_storage[DOMAIN] = json.loads((FIXTURES / "v1_2.json").read_text())
    store = VentilationStore(hass)
    await store.async_load({"room_a", "room_gone"})
    assert hass_storage[DOMAIN]["minor_version"] == 3
    state = state_from_dict(store.room("room_a"))
    session = state.session
    assert session is not None
    # 1.2 counted down for every open window: an airing running during the update goes on
    assert session.needed_at == session.opened_at == T0
    assert session.settled
    # allowing for the moisture that returns from the air at the opening, as before
    assert session.start is not None
    assert session.peak is not None
    assert session.peak.excess == pytest.approx(session.start.excess)
    assert session.peak.at == session.start.at
    assert session.count == 2
    assert state.learned.rates[2].open == Cluster(0.07, 3)  # the rest is untouched
    assert state_from_dict(store.room("room_gone")).session is None


async def test_a_1_1_store_is_migrated(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    hass_storage[DOMAIN] = json.loads((FIXTURES / "v1_1.json").read_text())
    store = VentilationStore(hass)
    await store.async_load({"room_a", "room_gone"})
    # written before stores carried the time of their last write: it may have been long ago
    assert store.downtime == timedelta.max
    state = state_from_dict(store.room("room_a"))
    # the one open and one tilted rate become those of one window
    assert state.learned.rates == {1: Rates(Cluster(0.05, 4), Cluster(0.006, 2), Cluster())}
    assert state.learned.rebound == 0.32
    assert state.learned.days == 3
    assert state.learned.last is not None
    assert state.learned.last.windows == 1
    assert state.session is None  # a running airing is not carried over
    assert state.rebound is not None
    assert state.closed_at == datetime(2026, 1, 9, 7, 35, tzinfo=UTC)
    assert not state.humid
    # a room that had learned nothing has no rates, not seeds that look learned
    assert state_from_dict(store.room("room_gone")).learned == Learned()


async def test_a_room_that_is_new_has_nothing_stored(hass: HomeAssistant) -> None:
    store = VentilationStore(hass)
    await store.async_load({"room_a"})
    assert store.room("room_a") is None
    assert store.downtime is None
    assert state_from_dict(None) == RoomState()


def test_a_state_survives_the_round_trip() -> None:
    state = RoomState(
        learned=Learned(
            rates={
                1: Rates(Cluster(0.04, 2), Cluster(0.007, 1), Cluster(0.01, 1)),
                3: Rates(open=Cluster(0.1, 1)),
            },
            rebound=0.3,
            drop=0.01,
            days=2,
            last_day="2026-01-10",
            last=Airing(T0, 6.5, 7.0, 5.0, 0.05, Opening.COVERED, 3),
        ),
        session=Session(
            opened_at=T0,
            start=START,
            door_only=True,
            stretch_at=None,
            open_time=timedelta(seconds=75),
            closed_at=T0 + timedelta(seconds=75),
            samples=[
                Sample(T0 + timedelta(seconds=30), 7.0, 21.0, fresh=True),
                Sample(T0 + timedelta(minutes=1), 6.5, 20.5, fresh=False),
            ],
            position=Opening.TILTED,
            mixed=True,
            needed_at=T0 + timedelta(seconds=20),
            peak=Sample(T0 + timedelta(seconds=40), 9.0, 20.5, fresh=False),
            settled=True,
            judged=True,
            done_at=T0 + timedelta(seconds=60),
            count=2,
            covered=True,
            count_at=None,
            seconds={(1, False): 20.0, (2, True): 55.0},
            mild=True,
            interrupted=True,
        ),
        rebound=Rebound(T0, 7.0, 5.0),
        closed_at=T0,
        humid=True,
        condensing=True,
        helps=True,
    )
    room = stored(
        state,
        openings={"binary_sensor.window": Opening.UNKNOWN, "sensor.handle": Opening.TILTED},
        closed_covers={"cover.b", "cover.a"},
    )
    assert json.loads(json.dumps(room)) == room  # plain JSON
    assert room["openings"] == {"binary_sensor.window": "unknown", "sensor.handle": "tilted"}
    assert room["closed_covers"] == ["cover.a", "cover.b"]
    assert state_from_dict(room) == state


def test_a_fresh_state_survives_the_round_trip() -> None:
    room = stored(RoomState(), replayed=False)
    assert room["replayed"] is False
    assert room["session"] is None
    assert state_from_dict(room) == RoomState()
    # a session of a room that had no values when its window opened
    state = RoomState(session=Session(opened_at=T0, start=None, door_only=False, stretch_at=T0))
    assert state_from_dict(stored(state)) == state


def test_the_samples_of_an_airing_too_long_to_teach_anything_are_not_stored() -> None:
    def session(minutes: float) -> Session:
        sample = Sample(T0 + timedelta(minutes=minutes), 5.0, 20.0, fresh=True)
        return Session(opened_at=T0, start=START, door_only=False, stretch_at=T0, samples=[sample])

    assert len(stored(RoomState(session=session(61)))["session"]["samples"]) == 1
    assert stored(RoomState(session=session(63)))["session"]["samples"] == []


def test_what_changes_with_every_report_is_not_worth_a_prompt_write() -> None:
    def room(*, samples: int, seconds: float, done: bool = False) -> Any:
        running = Session(
            opened_at=T0,
            start=START,
            door_only=False,
            stretch_at=T0,
            samples=[
                Sample(T0 + timedelta(minutes=m + 1), 6.0, 20.0, fresh=True) for m in range(samples)
            ],
            count_at=T0 + timedelta(seconds=seconds),
            seconds={(1, False): seconds},
            done_at=T0 if done else None,
        )
        return stored(RoomState(session=running))

    assert structure(None) is None
    assert structure(stored(RoomState())) == stored(RoomState())
    early, later = room(samples=1, seconds=60), room(samples=3, seconds=180)
    assert early != later
    assert structure(early) == structure(later)
    assert structure(early) != structure(room(samples=3, seconds=180, done=True))
