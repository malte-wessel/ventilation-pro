"""Sessions: what counts as an airing, where it starts and ends, and what it collects."""

from __future__ import annotations

from datetime import timedelta
from math import exp

import pytest

from custom_components.ventilation_pro.engine.model import Opening, RoomState
from custom_components.ventilation_pro.engine.session import interrupt
from tests.python.engine.support import Room, at

SECOND = 1 / 60


def test_a_session_ends_two_minutes_after_the_window_closed() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    room.at(5, excess=5.5, window=True)
    room.at(5.5, excess=5.5)
    room.at(7.4, excess=5.4)
    assert room.session() is not None
    assert room.last() is None
    room.at(7.5, excess=5.4)
    assert room.session() is None
    last = room.last()
    assert last is not None
    assert last.closed_at == at(5.5)
    assert last.minutes == 5.5
    assert room.state.closed_at == at(5.5)


def test_what_the_sensors_report_after_closing_still_belongs_to_the_airing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    for minute in (1.0, 2.0, 3.0, 4.0):
        room.at(minute, excess=7.0 - 0.2 * minute, window=True)
    room.at(4.5, excess=6.2)
    room.at(5.5, excess=5.6)  # the sensor catches up
    room.at(7, excess=5.9)
    assert room.state.learned.last is not None
    assert room.state.learned.last.end_excess == pytest.approx(5.6)


def test_a_contact_that_flaps_for_a_second_continues_the_session() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    for minute in (2.0, 4.0, 6.0, 8.0):
        room.at(minute, excess=7.0 * exp(-0.03 * minute), window=True)
    room.at(8.5, excess=5.5)
    room.at(8.5 + SECOND, excess=5.5, window=True)
    session = room.state.session
    assert session is not None
    assert session.opened_at == at(0)
    assert session.closed_at is None
    room.at(12, excess=5.0, window=True)
    room.at(12.5, excess=5.0)
    room.at(15, excess=5.0)
    last = room.state.learned.last
    assert last is not None
    assert last.minutes == 12.5
    assert last.start_excess == pytest.approx(7.0)
    assert room.rates().open.sessions == 1


def test_a_window_reopened_after_the_session_ended_is_a_new_airing() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=0.06)
    first = room.state.learned.last
    room.airing(10, 4, excess=5.0, rate=0.06)
    second = room.state.learned.last
    assert first is not None
    assert second is not None
    assert second.closed_at == at(14)
    assert second.start_excess == pytest.approx(5.0)
    assert room.rates().open.sessions == 2


def test_a_window_reopened_long_after_closing_starts_at_once() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    room.at(5, excess=6.0)
    reopened = room.at(30, excess=6.5, window=True)  # nothing in between ended the first one
    assert room.state.learned.last is not None
    assert room.state.learned.last.closed_at == at(5)
    assert room.state.session is not None
    assert room.state.session.opened_at == at(30)
    assert reopened.remaining_minutes == 8


def test_an_opening_shorter_than_a_minute_is_ignored() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    room.at(59 * SECOND, excess=7.0)
    room.at(5, excess=7.0)
    assert room.state.session is None
    assert room.state.learned.last is None
    assert room.state.closed_at is None


def test_short_openings_do_not_add_up_to_an_airing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    room.at(0.5, excess=7.0)
    room.at(1, excess=7.0, window=True)  # again, for 36 seconds
    room.at(1.6, excess=7.0)
    room.at(4, excess=7.0)
    assert room.last() is None


def test_an_airing_starts_at_the_window_not_at_a_door_someone_walked_through() -> None:
    fresh = Room().at(2, rh=63.0, outdoor=-2.0, window=True)
    room = Room()
    room.at(0, rh=63.0, outdoor=-2.0, door=True)
    room.at(0.3, rh=63.0, outdoor=-2.0)
    opened = room.at(2, rh=63.0, outdoor=-2.0, window=True)  # within the same two minutes
    assert opened.remaining_minutes == fresh.remaining_minutes == 6  # the whole limit
    session = room.session()
    assert session is not None
    assert session.opened_at == at(2)
    assert session.start is not None
    assert session.start.at == at(2)


def test_an_airing_starts_at_the_window_not_at_a_door_that_has_been_open_a_while() -> None:
    room = Room()
    room.at(0, rh=63.0, outdoor=-2.0, door=True)
    opened = room.at(4, rh=63.0, outdoor=-2.0, door=True, window=True)
    assert opened.remaining_minutes == 6
    assert room.at(7, rh=62.5, outdoor=-2.0, door=True, window=True).remaining_minutes == 3
    # a door that already was an airing goes on when a window joins it
    room = Room()
    room.at(0, rh=63.0, outdoor=-2.0, door=True)
    assert room.at(5, rh=63.0, outdoor=-2.0, door=True).remaining_minutes == 1
    assert room.at(5.5, rh=63.0, outdoor=-2.0, door=True, window=True).remaining_minutes == 1


def test_a_door_has_to_be_open_five_minutes_to_count() -> None:
    room = Room()
    room.at(0, excess=7.0, door=True)
    room.at(4.9, excess=6.5)
    room.at(8, excess=6.5)
    assert room.last() is None
    assert room.state.closed_at is None
    room.at(10, excess=7.0, door=True)
    for minute in (11.0, 12.0, 13.0, 14.0, 15.0):
        room.at(minute, excess=7.0 * exp(-0.04 * (minute - 10)), door=True)
    room.at(15.5, excess=5.6)
    room.at(18, excess=5.6)
    last = room.last()
    assert last is not None
    assert last.closed_at == at(15.5)
    assert room.rates().open.sessions == 1


def test_only_new_reports_are_samples() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    session = room.state.session
    assert session is not None
    assert session.start is not None
    assert session.samples == []  # the air at the opening is the start, not a sample
    room.at(1, excess=6.8, window=True)
    room.at(2, excess=6.8, window=True, stale=True)  # reported long ago: not new
    assert [sample.at for sample in session.samples] == [at(1)]
    room.at(3, excess=6.5, window=True)
    assert [sample.at for sample in session.samples] == [at(1), at(3)]
    assert session.open_for(at(3)) == timedelta(minutes=3)
    # the humidity that arrives with the temperature completes the same report
    room.at(3, excess=6.2, window=True)
    assert [sample.at for sample in session.samples] == [at(1), at(3)]
    assert session.samples[-1].excess == pytest.approx(6.2)


def test_the_position_of_a_session_is_the_last_one_reported() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    session = room.state.session
    assert session is not None
    positions = [session.position]
    room.at(1, excess=7.0, window=True, position=Opening.TILTED)
    room.at(2, excess=7.0, window=True, position=Opening.TILTED)
    positions.append(session.position)
    mixed = [session.mixed]
    room.at(3, excess=7.0, window=True, position=Opening.OPEN)
    positions.append(session.position)
    mixed.append(session.mixed)
    assert positions == [Opening.UNKNOWN, Opening.TILTED, Opening.OPEN]
    assert mixed == [False, True]


def test_an_airing_too_long_to_teach_anything_keeps_only_its_newest_sample() -> None:
    room = Room()
    room.at(0, rh=58.0, outdoor=19.0, outdoor_rh=60.0, window=True)
    for minute in range(1, 63):
        room.at(float(minute), rh=58.0, outdoor=19.0, outdoor_rh=60.0, window=True)
    session = room.session()
    assert session is not None
    # An hour plus the two minutes after closing is kept: it may still be evidence.
    assert len(session.samples) == 62
    for minute in range(63, 600):
        room.at(float(minute), rh=58.0, outdoor=19.0, outdoor_rh=60.0, window=True)
    assert [sample.at for sample in session.samples] == [at(599)]


def test_a_long_airing_still_tells_tilted_from_open_while_its_sensors_are_quiet() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    for minute in range(1, 65):
        room.at(float(minute), excess=7.0, window=True)
    session = room.session()
    assert session is not None
    assert [sample.at for sample in session.samples] == [at(64)]
    # no report for a while: the newest sample still says how the air behaved
    assert room.at(80, excess=7.0, window=True, stale=True).opening is Opening.TILTED
    room.at(81, excess=7.0, window=True)
    assert [sample.at for sample in session.samples] == [at(81)]


def test_an_airing_home_assistant_did_not_watch_all_the_time_teaches_nothing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    for minute in (1.0, 2.0, 3.0, 4.0):
        room.at(minute, excess=7.0 * exp(-0.06 * minute), window=True)
    interrupt(room.state)  # it was down from here; the window was closed in the meantime
    room.at(30, excess=5.5)
    room.at(33, excess=5.5)
    last = room.last()
    assert last is not None
    assert last.rate is None
    assert room.state.learned.sessions == 0
    interrupt(RoomState())  # nothing was open: nothing to mark
