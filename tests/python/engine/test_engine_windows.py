"""Several windows and covers: a room learns a rate per number of open windows and per cover."""

from __future__ import annotations

from dataclasses import replace
from math import exp, log, sqrt

import pytest

from custom_components.ventilation_pro.engine.learn import classify, cluster_rate
from custom_components.ventilation_pro.engine.model import (
    COVER_RATIO,
    SEED_RATE,
    Cluster,
    Contact,
    Learned,
    Opening,
    Rates,
    RoomConfig,
    RoomState,
    State,
    WaitingFor,
)
from tests.python.engine.support import Room, air, learned

SCALE = sqrt(20 / 21)  # the rooms here are aired at 21 K to outdoors
ONE = log(7.0 / 5.8) / 5  # one window: 7.0 → 5.8 g/m³ in five minutes
TWO = log(7.0 / 4.6) / 5  # two windows across the room: a draught


# --- how many windows are open ------------------------------------------------------------------


def test_a_room_learns_a_rate_for_each_number_of_open_windows() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=ONE, second=False)
    room.airing(120, 5, excess=7.0, rate=TWO, second=True)
    assert room.rates(1).open.rate == pytest.approx(ONE * SCALE, rel=0.02)
    assert room.rates(1).open.sessions == 1
    assert room.rates(2).open.rate == pytest.approx(TWO * SCALE, rel=0.02)
    assert room.rates(2).open.sessions == 1
    last = room.last()
    assert last is not None
    assert last.windows == 2
    assert last.opening is Opening.OPEN  # faster than one window, but not "the other opening"
    # one window again does not touch what two windows taught
    room.airing(240, 5, excess=7.0, rate=ONE, second=False)
    assert room.rates(2).open.sessions == 1
    assert room.rates(1).open.sessions == 2


def test_a_number_of_windows_not_aired_with_yet_follows_in_proportion() -> None:
    assert cluster_rate(Learned(), Opening.OPEN, 2) == pytest.approx(2 * SEED_RATE)
    one = learned(open=Cluster(0.02, 3))
    assert cluster_rate(one, Opening.OPEN, 1) == 0.02
    assert cluster_rate(one, Opening.OPEN, 2) == pytest.approx(0.04)
    assert cluster_rate(one, Opening.TILTED, 3) == pytest.approx(0.01)
    two = learned(open=Cluster(0.06, 2), windows=2)
    assert cluster_rate(two, Opening.OPEN, 1) == pytest.approx(0.03)
    # between two learned numbers the nearer one counts, the smaller on a tie
    both = Learned(rates={1: Rates(open=Cluster(0.02, 1)), 3: Rates(open=Cluster(0.09, 1))})
    assert cluster_rate(both, Opening.OPEN, 2) == pytest.approx(0.04)
    assert cluster_rate(both, Opening.OPEN, 4) == pytest.approx(0.12)
    assert classify(one, 0.03, 2) is Opening.OPEN
    assert classify(one, 0.012, 2) is Opening.TILTED


def test_the_recommended_minutes_assume_every_window_open() -> None:
    known = learned(open=Cluster(0.08, 3))
    one = Room(state=RoomState(known)).at(0, rh=63.0, outdoor=7.0)
    two = Room(state=RoomState(known)).at(0, rh=63.0, outdoor=7.0, second=False)
    assert one.minutes is not None
    assert two.minutes is not None
    assert two.minutes < one.minutes


def test_a_room_with_doors_only_or_no_contacts_assumes_one_opening() -> None:
    assert air(0).windows == 1  # one window and one door: the window
    assert air(0, second=False).windows == 2
    assert replace(air(0), contacts=(Contact(False, door=True),) * 2).windows == 2
    assert replace(air(0), contacts=()).windows == 1


def test_the_countdown_uses_the_windows_that_are_open_now() -> None:
    known = learned(open=Cluster(0.08, 3))
    one = Room(state=RoomState(known))
    two = Room(state=RoomState(known))
    one.at(0, excess=7.3, outdoor=7.0, window=True, second=False)
    two.at(0, excess=7.3, outdoor=7.0, window=True, second=True)
    slow = one.at(1, excess=7.2, outdoor=7.0, window=True, second=False)
    fast = two.at(1, excess=7.2, outdoor=7.0, window=True, second=True)
    assert slow.remaining_minutes is not None
    assert fast.remaining_minutes is not None
    assert fast.remaining_minutes < slow.remaining_minutes
    assert fast.waiting_for is WaitingFor.TARGET


def test_closing_two_windows_one_after_the_other_still_teaches_two_windows() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, second=True)
    for minute in (1.0, 2.0, 3.0, 4.0, 5.0):
        room.at(minute, excess=7.0 * exp(-TWO * minute), window=True, second=True)
    room.at(5.2, excess=4.6, window=True, second=False)  # the second one twelve seconds earlier
    room.at(5.4, excess=4.6, second=False)
    room.at(8, excess=4.6, second=False)
    assert room.rates(2).open.sessions == 1
    assert room.rates(1).sessions == 0
    session_windows = room.last()
    assert session_windows is not None
    assert session_windows.windows == 2


def test_an_airing_with_one_then_two_windows_teaches_neither() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, second=False)
    for minute in (1.0, 2.0, 3.0):
        room.at(minute, excess=7.0 * exp(-ONE * minute), window=True, second=False)
    for minute in (4.0, 5.0, 6.0):
        room.at(minute, excess=6.0 * exp(-TWO * (minute - 3)), window=True, second=True)
    room.at(6.5, excess=4.0, second=False)
    room.at(9, excess=4.0, second=False)
    assert room.state.learned.sessions == 0
    last = room.last()
    assert last is not None
    assert last.rate is None
    assert last.windows == 1  # open the longer, but not nearly all the time


def test_a_flap_does_not_change_how_many_windows_were_open() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, second=True)
    room.at(2, excess=6.0, window=True, second=True)
    room.at(2.5, excess=6.0, second=False)
    room.at(2.6, excess=6.0, window=True, second=True)  # back within seconds
    room.at(5, excess=4.8, window=True, second=True)
    room.at(5.5, excess=4.6, second=False)
    room.at(8, excess=4.6, second=False)
    assert room.rates(2).open.sessions == 1


# --- covers -------------------------------------------------------------------------------------


def test_a_window_behind_a_closed_cover_is_an_airing_of_its_own_kind() -> None:
    opened = Room().at(0, excess=7.0, window=True, covered=True)
    assert opened.state is State.AIRING
    assert opened.opening is Opening.COVERED
    room = Room()
    room.airing(10, 20, excess=7.0, rate=0.012, covered=True)
    rates = room.rates()
    assert rates.covered.sessions == 1
    assert rates.covered.rate == pytest.approx(0.012 * SCALE, rel=0.03)
    assert rates.open.sessions == 0
    assert rates.tilted.sessions == 0
    last = room.last()
    assert last is not None
    assert last.opening is Opening.COVERED
    # the same room with the cover up is expected to be faster by the usual factor
    assert cluster_rate(room.state.learned, Opening.OPEN) == pytest.approx(
        rates.covered.rate * COVER_RATIO
    )


def test_a_covered_airing_counts_down_with_the_covered_rate() -> None:
    known = learned(open=Cluster(0.2, 3), covered=Cluster(0.01, 2))
    covered = Room(state=RoomState(known)).at(0, excess=7.3, outdoor=7.0, window=True, covered=True)
    free = Room(state=RoomState(known)).at(0, excess=7.3, outdoor=7.0, window=True)
    assert free.waiting_for is WaitingFor.TARGET
    assert covered.waiting_for is WaitingFor.LIMIT  # it would take longer than allowed


def test_a_covered_window_beside_an_open_one_does_not_count() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, covered=True, second=True)
    for minute in (1.0, 2.0, 3.0, 4.0, 5.0):
        room.at(minute, excess=7.0 * exp(-ONE * minute), window=True, covered=True, second=True)
    room.at(5.5, excess=5.8, second=False)
    room.at(8, excess=5.8, second=False)
    assert room.rates(1).open.sessions == 1  # one window's worth of air
    assert room.rates(2).sessions == 0
    assert room.rates(1).covered.sessions == 0


def test_a_cover_that_goes_up_half_way_through_spoils_the_airing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, covered=True)
    room.at(1, excess=6.9, window=True, covered=True)
    showing = [  # the cover went up
        room.at(minute, excess=7.0 * exp(-ONE * minute), window=True).opening
        for minute in (2.0, 3.0, 4.0, 5.0)
    ]
    assert Opening.COVERED not in showing
    room.at(5.5, excess=5.8)
    room.at(8, excess=5.8)
    assert room.state.learned.sessions == 0
    last = room.last()
    assert last is not None
    assert last.rate is None


def test_a_cover_raised_right_after_opening_does_not_spoil_the_airing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, covered=True)
    room.at(0.3, excess=7.0, window=True)  # up after twenty seconds
    for minute in (1.0, 2.0, 3.0, 4.0, 5.0):
        room.at(minute, excess=7.0 * exp(-ONE * minute), window=True)
    room.at(5.5, excess=5.8)
    room.at(8, excess=5.8)
    assert room.rates().open.sessions == 1
    assert room.rates().covered.sessions == 0


def test_a_contact_that_knows_tilted_is_overruled_by_a_closed_cover() -> None:
    room = Room()
    result = room.at(0, excess=7.0, window=True, covered=True, position=Opening.TILTED)
    assert result.opening is Opening.COVERED


def test_closed_covers_keep_the_pane_warmer_if_the_room_says_so() -> None:
    config = RoomConfig(glass_factor=0.55, glass_factor_covered=0.7)
    bare = Room(config).at(0, rh=50.0, outdoor=-5.0)
    shuttered = Room(config).at(0, rh=50.0, outdoor=-5.0, shuttered=True)
    assert bare.glass_temperature == pytest.approx(-5 + 0.55 * 26)
    assert shuttered.glass_temperature == pytest.approx(-5 + 0.7 * 26)
    assert bare.state is State.DUE
    assert shuttered.state is State.IDLE
    # without a second factor covers change nothing for the pane
    plain = Room(RoomConfig(glass_factor=0.55)).at(0, rh=50.0, outdoor=-5.0, shuttered=True)
    assert plain.glass_temperature == pytest.approx(bare.glass_temperature)
