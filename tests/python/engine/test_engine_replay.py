"""Learning from a recorded history gives what living through it would have."""

from __future__ import annotations

from math import exp, log, sqrt

import pytest

from custom_components.ventilation_pro.engine.model import (
    Contact,
    Opening,
    Pair,
    Reading,
    RoomConfig,
)
from custom_components.ventilation_pro.engine.replay import Event, Layout, collect, replay
from tests.python.engine.support import at, humidity_for

LAYOUT = Layout(
    pairs=(("t", "h"),),
    outdoor_temperature="out_t",
    outdoor_humidity="out_h",
    contacts=(("window", False), ("door", True)),
)
RATE = log(7.0 / 5.2) / 5


def airing(start: float, minutes: int, rate: float, contact: str = "window") -> list[Event]:
    """Recorded events of an airing: reports every minute from before it to after it."""
    events = [
        Event(at(start - 2), "out_t", 0.0),
        Event(at(start - 2), "out_h", 80.0),
        Event(at(start), contact, Opening.UNKNOWN),
        Event(at(start + minutes), contact, None),
    ]
    for minute in range(-1, minutes + 4):
        open_for = min(max(minute, 0), minutes)
        excess = 7.0 * exp(-rate * open_for)
        events += [
            Event(at(start + minute), "t", 21.0),
            Event(at(start + minute), "h", humidity_for(excess, 21.0, 0.0, 80.0)),
        ]
    return events


def test_a_recorded_airing_teaches_the_rate() -> None:
    learned = replay(RoomConfig(), LAYOUT, airing(0, 5, RATE), at(60))
    assert learned.open.sessions == 1
    assert learned.open.rate == pytest.approx(RATE * sqrt(20 / 21), rel=0.01)
    assert learned.last is not None
    assert learned.last.closed_at == at(5)


def test_events_are_replayed_in_the_order_they_happened() -> None:
    events = airing(0, 5, RATE) + airing(200, 5, RATE)
    learned = replay(RoomConfig(), LAYOUT, reversed(events), at(300))
    assert learned.open.sessions == 2


def test_an_airing_at_the_very_end_of_the_history_still_counts() -> None:
    events = [event for event in airing(0, 5, RATE) if event.at <= at(5)]
    learned = replay(RoomConfig(), LAYOUT, events, at(10))
    assert learned.last is not None
    assert learned.last.closed_at == at(5)


def test_a_recorded_door_passing_teaches_nothing() -> None:
    learned = replay(RoomConfig(), LAYOUT, airing(0, 2, RATE, contact="door"), at(60))
    assert learned.last is None


def test_a_sensor_that_dropped_out_has_no_value() -> None:
    events = airing(0, 5, RATE)
    events.append(Event(at(-0.5), "h", None))  # gone when the window opens, back right after
    learned = replay(RoomConfig(), LAYOUT, events, at(60))
    assert learned.open.sessions == 0
    assert learned.last is not None
    assert learned.last.start_excess is None


def test_a_recorded_contact_position_labels_the_airing() -> None:
    layout = Layout(
        pairs=(("t", "h"),), outdoor_temperature="out_t", outdoor_humidity="out_h", position="pos"
    )
    events = airing(0, 5, RATE, contact="pos")
    events = [
        Event(e.at, e.key, Opening.TILTED) if e.value is Opening.UNKNOWN else e for e in events
    ]
    learned = replay(RoomConfig(), layout, events, at(60))
    assert learned.tilted.sessions == 1
    assert learned.open.sessions == 0


def test_a_layout_lists_its_sources_once() -> None:
    layout = Layout(
        pairs=(("t1", "h1"), ("t1", "h2")),
        outdoor_temperature="out_t",
        outdoor_humidity="out_h",
        contacts=(("window", False), ("door", True)),
        room_temperature="room_t",
        position="pos",
    )
    assert layout.numbers == ("t1", "h1", "h2", "out_t", "out_h", "room_t")
    assert layout.openings == ("window", "door", "pos")
    assert LAYOUT.numbers == ("t", "h", "out_t", "out_h")
    assert LAYOUT.openings == ("window", "door")


def test_inputs_are_collected_by_key() -> None:
    layout = Layout(
        pairs=(("t1", "h1"), ("t2", "h2")),
        outdoor_temperature="out_t",
        outdoor_humidity="out_h",
        contacts=(("window", False), ("door", True)),
        room_temperature="room_t",
        position="pos",
    )
    numbers = {key: Reading(float(index), at(index)) for index, key in enumerate(layout.numbers)}
    del numbers["h2"]
    inputs = collect(layout, numbers, {"door": Opening.UNKNOWN})
    assert inputs.pairs == (
        Pair(numbers["t1"], numbers["h1"]),
        Pair(numbers["t2"], None),
    )
    assert inputs.outdoor_temperature == numbers["out_t"]
    assert inputs.outdoor_humidity == numbers["out_h"]
    assert inputs.room_temperature == numbers["room_t"]
    assert inputs.contacts == (Contact(False), Contact(True, door=True), Contact(False))
    assert inputs.position is Opening.UNKNOWN

    inputs = collect(layout, numbers, {"pos": Opening.TILTED})
    assert inputs.contacts == (Contact(False), Contact(False, door=True), Contact(True))
    assert inputs.position is Opening.TILTED

    plain = collect(LAYOUT, {}, {"window": Opening.UNKNOWN})
    assert plain.contacts == (Contact(True), Contact(False, door=True))
    assert plain.room_temperature is None
    assert plain.outdoor_temperature is None
