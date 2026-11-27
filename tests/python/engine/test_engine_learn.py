"""What airings teach a room: rates per opening, the rebound, the cooling – and what does not."""

from __future__ import annotations

from math import exp, log, sqrt

import pytest

from custom_components.ventilation_pro.engine.learn import (
    classify,
    cluster_rate,
    rate_at,
    reference_rate,
)
from custom_components.ventilation_pro.engine.model import (
    COVER_RATIO,
    SEED_RATE,
    TILT_RATIO,
    Cluster,
    Learned,
    Opening,
    RoomState,
)
from tests.python.engine.support import Room, at, learned

# Two windows wide open on a winter day: 7.0 → 5.2 g/m³ in five minutes at 21 K.
FAST = log(7.0 / 5.2) / 5
FAST_REFERENCE = FAST * sqrt(20 / 21)
DAY = 24 * 60


def test_rates_are_normalised_to_twenty_kelvin_and_back() -> None:
    assert reference_rate(0.06, 20.0) == pytest.approx(0.06)
    assert reference_rate(0.06, 5.0) == pytest.approx(0.12)
    assert reference_rate(0.06, 1.0) == pytest.approx(0.12)  # below 5 K it stays at 5 K
    assert rate_at(0.06, 5.0) == pytest.approx(0.03)
    for delta in (5.0, 12.0, 27.0):
        assert rate_at(reference_rate(0.04, delta), delta) == pytest.approx(0.04)


def test_the_first_airing_replaces_the_seed() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST)
    known = room.state.learned
    assert 0.055 <= room.rates().open.rate <= 0.06
    assert room.rates().open.rate == pytest.approx(FAST_REFERENCE, rel=0.01)
    assert room.rates().open.sessions == 1
    assert room.rates().tilted.sessions == 0
    assert known.days == 1
    last = known.last
    assert last is not None
    assert last.closed_at == at(5)
    assert last.minutes == 5.0
    assert last.start_excess == pytest.approx(7.0)
    assert last.end_excess == pytest.approx(5.2)
    assert last.rate == pytest.approx(FAST_REFERENCE, rel=0.01)
    assert last.opening is Opening.OPEN


def test_the_same_window_at_another_temperature_learns_the_same_rate() -> None:
    mild = Room()
    mild.airing(0, 5, excess=4.0, rate=FAST_REFERENCE * sqrt(10 / 20), outdoor=11.0)
    assert mild.rates().open.rate == pytest.approx(FAST_REFERENCE, rel=0.01)


def test_later_airings_move_the_rate_a_step() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST)
    first = room.rates().open.rate
    room.airing(120, 5, excess=7.0, rate=FAST / 2)
    known = room.state.learned
    assert room.rates().open.sessions == 2
    assert room.rates().open.rate == pytest.approx(first * 0.5**0.3, rel=0.01)
    assert known.days == 1  # the same day
    room.airing(DAY + 120, 5, excess=7.0, rate=FAST)
    assert room.state.learned.days == 2


def test_a_much_slower_airing_is_the_tilted_window() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST)
    room.airing(120, 40, excess=7.0, rate=0.008)
    known = room.state.learned
    assert room.rates().open.sessions == 1
    assert room.rates().open.rate == pytest.approx(FAST_REFERENCE, rel=0.01)
    assert room.rates().tilted.sessions == 1
    assert room.rates().tilted.rate == pytest.approx(0.008 * sqrt(20 / 21), rel=0.02)
    assert known.last is not None
    assert known.last.opening is Opening.TILTED


def test_a_room_only_ever_tilted_learns_which_was_which_once_it_is_opened_wide_twice() -> None:
    room = Room()
    room.airing(0, 40, excess=7.0, rate=0.006)
    assert room.rates().open.sessions == 1  # nothing to compare it with yet
    # The first wide-open airing is only remembered: it could be a draught or a gust.
    room.airing(120, 5, excess=7.0, rate=0.04)
    assert room.rates().open.rate == pytest.approx(0.006 * sqrt(20 / 21), rel=0.02)
    assert room.rates().open.sessions == 1
    assert room.rates().tilted.sessions == 0
    first = room.last()
    assert first is not None
    assert first.rate == pytest.approx(0.04 * sqrt(20 / 21), rel=0.02)
    assert first.opening is Opening.OPEN
    # The second one like it settles which was which.
    room.airing(240, 5, excess=7.0, rate=0.042)
    rates = room.rates()
    assert rates.tilted.rate == pytest.approx(0.006 * sqrt(20 / 21), rel=0.02)
    assert rates.tilted.sessions == 1
    assert rates.open.rate == pytest.approx(0.042 * sqrt(20 / 21), rel=0.02)
    assert rates.open.sessions == 2
    assert rates.candidate is None


def test_one_unusually_fast_airing_does_not_turn_open_into_tilted() -> None:
    room = Room()
    for start in (0, 120, 240):
        room.airing(start, 5, excess=7.0, rate=0.05)
    usual = room.rates().open.rate
    room.airing(360, 5, excess=7.0, rate=0.25)  # a storm, or the door across the hall open
    rates = room.rates()
    assert rates.open == Cluster(usual, 3)
    assert rates.tilted.sessions == 0
    # a normal airing afterwards is still an open one, and the outlier is not confirmed by it
    room.airing(480, 5, excess=7.0, rate=0.05)
    assert room.rates().open.sessions == 4
    assert room.rates().tilted.sessions == 0
    last = room.last()
    assert last is not None
    assert last.opening is Opening.OPEN
    # nor by a second outlier of quite another size
    room.airing(600, 3, excess=7.0, rate=0.9)
    assert room.rates().tilted.sessions == 0


def test_a_draught_that_is_only_somewhat_faster_is_still_the_open_window() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=0.05)
    room.airing(120, 5, excess=7.0, rate=0.13)
    assert room.rates().open.sessions == 2
    assert room.rates().tilted.sessions == 0
    assert room.rates().candidate is None


def test_a_room_first_taken_for_tilted_is_corrected_by_two_much_slower_airings() -> None:
    room = Room()
    room.airing(0, 40, excess=12.0, rate=0.003)
    assert room.rates().tilted.sessions == 1
    room.airing(120, 60, excess=12.0, rate=0.0006)
    assert room.rates().tilted.rate == pytest.approx(0.003 * sqrt(20 / 21), rel=0.02)
    room.airing(300, 60, excess=12.0, rate=0.0006)
    rates = room.rates()
    assert rates.open.rate == pytest.approx(0.003 * sqrt(20 / 21), rel=0.02)
    assert rates.tilted.rate == pytest.approx(0.0006 * sqrt(20 / 21), rel=0.05)
    assert rates.tilted.sessions == 2
    last = room.last()
    assert last is not None
    assert last.opening is Opening.TILTED


def test_an_unlearned_opening_follows_the_learned_one() -> None:
    seeds = Learned()
    assert cluster_rate(seeds, Opening.OPEN) == SEED_RATE
    assert cluster_rate(seeds, Opening.UNKNOWN) == SEED_RATE
    assert cluster_rate(seeds, Opening.TILTED) == pytest.approx(SEED_RATE / TILT_RATIO)
    assert cluster_rate(seeds, Opening.COVERED) == pytest.approx(SEED_RATE / COVER_RATIO)
    only_open = learned(open=Cluster(0.06, 2))
    assert cluster_rate(only_open, Opening.TILTED) == pytest.approx(0.01)
    assert cluster_rate(only_open, Opening.COVERED) == pytest.approx(0.015)
    only_tilted = learned(tilted=Cluster(0.004, 2))
    assert cluster_rate(only_tilted, Opening.OPEN) == pytest.approx(0.024)
    assert cluster_rate(only_tilted, Opening.TILTED) == 0.004
    assert cluster_rate(only_tilted, Opening.COVERED) == pytest.approx(0.006)
    only_covered = learned(covered=Cluster(0.005, 1))
    assert cluster_rate(only_covered, Opening.OPEN) == pytest.approx(0.02)
    assert cluster_rate(only_covered, Opening.COVERED) == 0.005
    assert cluster_rate(only_covered, Opening.TILTED) == pytest.approx(0.02 / TILT_RATIO)
    every = learned(open=Cluster(0.05, 1), tilted=Cluster(0.02, 1), covered=Cluster(0.03, 1))
    assert cluster_rate(every, Opening.OPEN) == 0.05
    assert cluster_rate(every, Opening.TILTED) == 0.02
    assert cluster_rate(every, Opening.COVERED) == 0.03


def test_a_rate_belongs_to_the_nearer_opening_on_a_log_scale() -> None:
    known = learned(open=Cluster(0.04, 1), tilted=Cluster(0.01, 1))
    assert classify(known, 0.021) is Opening.OPEN
    assert classify(known, 0.019) is Opening.TILTED


def test_a_long_airing_is_fitted_through_all_its_samples() -> None:
    room = Room()
    for minute in range(21):
        room.at(float(minute), excess=7.0 * exp(-0.02 * minute), window=True)
    room.at(20.5, excess=7.0 * exp(-0.4))
    room.at(21, excess=3.0)  # one reading far off after closing
    room.at(23, excess=4.7)
    assert room.rates().open.rate == pytest.approx(0.02 * sqrt(20 / 21), rel=0.02)


def test_a_sensor_that_only_catches_up_after_closing_still_teaches_start_to_end() -> None:
    room = Room()
    for minute in range(21):
        room.at(float(minute), excess=7.0, window=True)
    room.at(20.5, excess=7.0)
    room.at(21, excess=6.0)
    room.at(23, excess=6.0)
    assert room.rates().open.rate == pytest.approx(log(7 / 6) / 20.5 * sqrt(20 / 21))


@pytest.mark.parametrize(
    ("minutes", "excess", "rate", "every"),
    [
        (2.5, 7.0, 0.06, 0.5),  # too short
        (61.0, 7.0, 0.01, 0.5),  # too long
        (5.0, 1.4, 0.06, 0.5),  # hardly wetter than outdoors to begin with
        (30.0, 2.0, 0.1, 0.5),  # ends too close to the outdoor air
        (5.0, 7.0, 0.005, 0.5),  # removed too little
        (5.0, 7.0, 0.06, 5.0),  # too few samples
    ],
)
def test_an_airing_that_is_no_evidence_teaches_nothing(
    minutes: float, excess: float, rate: float, every: float
) -> None:
    room = Room()
    room.airing(0, minutes, excess=excess, rate=rate, every=every, tail=5.0)
    known = room.state.learned
    assert known.sessions == 0
    assert cluster_rate(known, Opening.OPEN) == SEED_RATE
    assert known.days == 0
    assert known.last is not None  # it still was an airing
    assert known.last.rate is None
    assert known.last.opening is Opening.UNKNOWN
    assert room.state.rebound is None


def test_a_shower_during_the_airing_teaches_nothing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    for minute, excess in ((1, 7.0), (2, 7.5), (3, 6.5), (4, 6.0), (5, 5.5)):
        room.at(float(minute), excess=excess, window=True)
    room.at(5.5, excess=5.5)
    room.at(8, excess=5.5)
    assert room.rates().open.sessions == 0
    assert room.state.learned.last is not None


def test_stale_samples_are_no_evidence() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST, stale=True)
    assert room.state.learned.sessions == 0
    last = room.last()
    assert last is not None
    assert last.end_excess is None


def test_a_room_that_was_quiet_before_the_window_opened_still_learns() -> None:
    # Sensors that report only changes say nothing in a steady room; their last value is the
    # start of the airing all the same, and the reports during it show they are alive.
    room = Room()
    room.at(0, excess=7.0, window=True, stale=True)
    for minute in (1.0, 2.0, 3.0, 4.0, 5.0):
        room.at(minute, excess=7.0 * exp(-FAST * minute), window=True)
    room.at(5.5, excess=5.2)
    room.at(8, excess=5.2)
    assert room.rates().open.sessions == 1
    assert room.rates().open.rate == pytest.approx(FAST_REFERENCE, rel=0.1)


def test_a_room_without_values_when_the_window_opened_learns_nothing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True)
    room.state.session.start = None  # type: ignore[union-attr]
    for minute in (1.0, 2.0, 3.0, 4.0, 5.0):
        room.at(minute, excess=7.0 * exp(-FAST * minute), window=True)
    room.at(5.5, excess=5.2)
    room.at(8, excess=5.2)
    known = room.state.learned
    assert room.rates().open.sessions == 0
    assert known.last is not None
    assert known.last.start_excess is None
    assert known.last.end_excess == pytest.approx(5.2)


def test_a_contact_that_knows_the_position_labels_the_airing() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST, position=Opening.TILTED)
    known = room.state.learned
    assert room.rates().tilted.sessions == 1  # however fast it was
    assert room.rates().tilted.rate == pytest.approx(FAST_REFERENCE, rel=0.01)
    assert room.rates().open.sessions == 0
    assert known.last is not None
    assert known.last.opening is Opening.TILTED


def test_an_airing_that_went_from_tilted_to_open_teaches_nothing() -> None:
    room = Room()
    room.at(0, excess=7.0, window=True, position=Opening.TILTED)
    for minute in (1.0, 2.0, 3.0, 4.0, 5.0):
        room.at(minute, excess=7.0 * exp(-FAST * minute), window=True, position=Opening.OPEN)
    room.at(5.5, excess=5.2)
    room.at(8, excess=5.2)
    known = room.state.learned
    assert (room.rates().open.sessions, room.rates().tilted.sessions) == (0, 0)
    assert known.last is not None
    assert known.last.opening is Opening.OPEN


# --- cooling ----------------------------------------------------------------------------------


def test_how_fast_a_room_cools_is_learned_per_kelvin_to_outdoors() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST, cooling=0.3)
    assert room.state.learned.drop == pytest.approx(1.5 / (5 * 21))
    room.airing(120, 5, excess=7.0, rate=FAST, cooling=0.0)
    assert room.state.learned.drop == pytest.approx(0.7 * 1.5 / (5 * 21))


def test_an_airing_with_hardly_any_temperature_difference_teaches_nothing() -> None:
    # Close to the outdoor temperature the stack effect no longer drives the exchange (wind
    # does), so the rate cannot be put on the same scale as the others.
    room = Room()
    room.airing(0, 5, excess=4.0, rate=0.05, cooling=0.1, outdoor=18.0, outdoor_rh=50.0)
    assert room.state.learned.sessions == 0
    assert room.state.learned.drop is None
    assert room.last() is not None


def test_a_room_that_got_warmer_did_not_cool() -> None:
    room = Room()
    room.airing(0, 5, excess=7.0, rate=FAST, cooling=-0.2)
    assert room.state.learned.drop == 0.0


# --- rebound ----------------------------------------------------------------------------------


def aired(room: Room, start: float = 0.0) -> None:
    """Air from 7.0 to 5.2 g/m³ in five minutes."""
    room.airing(start, 5, excess=7.0, rate=FAST)


def test_the_moisture_that_comes_back_is_measured_half_an_hour_after_closing() -> None:
    room = Room()
    aired(room)
    room.at(20, excess=5.6)
    assert room.state.learned.rebound is None  # too early
    room.at(35, excess=5.2 + 0.35 * 1.8)
    assert room.state.learned.rebound == pytest.approx(0.35, abs=0.005)
    assert room.state.rebound is None
    room.at(40, excess=7.0)  # measured once
    assert room.state.learned.rebound == pytest.approx(0.35, abs=0.005)


def test_later_rebounds_move_the_share_a_step() -> None:
    room = Room(state=RoomState(Learned(rebound=0.2)))
    aired(room)
    room.at(35, excess=5.2 + 0.4 * 1.8)
    assert room.state.learned.rebound == pytest.approx(0.2 + 0.3 * 0.2, abs=0.005)


def test_a_learned_rebound_moves_the_target() -> None:
    little = Room(state=RoomState(Learned(rebound=0.0))).at(0, rh=62.0)
    much = Room(state=RoomState(Learned(rebound=0.5))).at(0, rh=62.0)
    assert little.target is not None
    assert much.target is not None
    assert much.target < little.target


def test_the_rebound_waits_for_a_fresh_sample_with_the_windows_closed() -> None:
    room = Room()
    aired(room)
    room.at(34.9, excess=6.0, door=True)  # someone walks through just then
    room.at(35.2, excess=6.0, door=True)
    room.at(35.3, excess=6.0)
    assert room.state.learned.rebound is None
    room.at(38, excess=6.0, stale=True)
    assert room.state.learned.rebound is None
    room.at(40, excess=5.2 + 0.5 * 1.8)
    assert room.state.learned.rebound == pytest.approx(0.5, abs=0.005)


def test_no_sample_in_time_is_no_rebound() -> None:
    room = Room()
    aired(room)
    room.at(51, excess=6.0)
    assert room.state.learned.rebound is None
    assert room.state.rebound is None


def test_a_room_wetter_than_before_the_airing_is_no_rebound() -> None:
    room = Room()
    aired(room)
    room.at(36, excess=7.5)
    assert room.state.learned.rebound is None
    assert room.state.rebound is None


def test_the_rebound_stays_between_nothing_and_most_of_it() -> None:
    room = Room()
    aired(room)
    room.at(36, excess=5.0)  # even drier
    assert room.state.learned.rebound == 0.0
    room = Room()
    aired(room)
    room.at(36, excess=6.95)
    assert room.state.learned.rebound == 0.6  # people add moisture in the same half hour


def test_the_next_airing_ends_the_wait_for_the_rebound() -> None:
    room = Room()
    aired(room)
    assert room.watch() is not None
    room.airing(15, 2.5, excess=5.6, rate=0.01)  # counts, but teaches nothing
    assert room.watch() is None
    room.at(36, excess=6.0)
    assert room.state.learned.rebound is None
