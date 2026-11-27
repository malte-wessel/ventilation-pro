"""A room at one moment: its air, whether airing is due, and when the window can close."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from math import exp, inf

import pytest

from custom_components.ventilation_pro.engine.model import (
    Cluster,
    HouseConfig,
    Inputs,
    Learned,
    Opening,
    Pair,
    Reading,
    Reason,
    RoomConfig,
    RoomState,
    Severity,
    State,
    WaitingFor,
)
from custom_components.ventilation_pro.engine.psychro import absolute_humidity
from custom_components.ventilation_pro.engine.room import limit_minutes, measure, step
from tests.python.engine.support import Room, air, at

# --- the room's air ---------------------------------------------------------------------------


def test_a_room_without_values_on_either_side_concludes_nothing() -> None:
    inputs = air(0)
    assert measure(replace(inputs, outdoor_temperature=None), at(0)) is None
    assert measure(replace(inputs, outdoor_humidity=None), at(0)) is None
    assert measure(replace(inputs, pairs=()), at(0)) is None
    half = Pair(Reading(21.0, at(0)), None)
    assert measure(replace(inputs, pairs=(half,)), at(0)) is None
    assert step(RoomConfig(), RoomState(), replace(inputs, pairs=(half,)), at(0)) is None


def test_a_humidity_out_of_range_is_no_value() -> None:
    inputs = air(0)
    for humidity in (0.0, 101.0):
        pair = Pair(Reading(21.0, at(0)), Reading(humidity, at(0)))
        assert measure(replace(inputs, pairs=(pair,)), at(0)) is None


def test_the_wettest_spot_decides_and_the_temperature_is_the_mean() -> None:
    dry = Pair(Reading(22.0, at(0)), Reading(45.0, at(0)))
    wet = Pair(Reading(20.0, at(0)), Reading(62.0, at(0)))
    climate = measure(replace(air(0), pairs=(dry, wet)), at(0))
    assert climate is not None
    assert climate.absolute_humidity == pytest.approx(absolute_humidity(20.0, 62.0))
    assert climate.humidity == 62.0
    assert climate.temperature == pytest.approx(21.0)
    assert climate.excess == pytest.approx(
        absolute_humidity(20.0, 62.0) - absolute_humidity(0.0, 80.0)
    )
    assert climate.fresh


def test_a_room_temperature_source_wins_over_the_sensors() -> None:
    climate = measure(air(0, temperature=20.0, room_temperature=22.5), at(0))
    assert climate is not None
    assert climate.temperature == 22.5


def test_a_fresh_pair_wins_over_a_stale_one() -> None:
    stale = Pair(Reading(21.0, at(-30)), Reading(80.0, at(-30)))
    fresh = Pair(Reading(21.0, at(-1)), Reading(50.0, at(-3)))
    climate = measure(replace(air(0), pairs=(stale, fresh)), at(0))
    assert climate is not None
    assert climate.humidity == 50.0
    assert climate.fresh
    assert climate.at == at(-1)


def test_a_quiet_room_keeps_its_last_values_but_they_are_not_fresh() -> None:
    climate = measure(air(0, rh=50.0, stale=True), at(0))
    assert climate is not None
    assert climate.humidity == 50.0
    assert not climate.fresh


def test_a_value_that_did_not_change_is_as_fresh_as_its_sensor() -> None:
    # Sensors report changes only: the temperature stood still while the humidity kept moving.
    steady = Pair(Reading(21.0, at(-45)), Reading(50.0, at(-1)))
    climate = measure(replace(air(0), pairs=(steady,)), at(0))
    assert climate is not None
    assert climate.fresh
    assert climate.at == at(-1)


# --- windows closed ---------------------------------------------------------------------------


def test_a_dry_room_is_idle() -> None:
    result = Room().at(0, rh=45.0)
    assert result.state is State.IDLE
    assert result.reason is Reason.NONE
    assert result.severity is Severity.OK
    assert result.minutes is None
    assert result.target is None
    assert result.opening is Opening.UNKNOWN


def test_a_humid_room_is_due() -> None:
    result = Room().at(0, rh=62.0)
    assert result.state is State.DUE
    assert result.reason is Reason.HUMIDITY
    assert result.severity is Severity.ELEVATED
    assert result.remaining_minutes is None
    assert result.waiting_for is None
    # aims below 55 %: part of the moisture comes back
    assert result.target is not None
    assert result.target < absolute_humidity(21.0, 55.0)


def test_a_very_humid_room_is_high() -> None:
    assert Room().at(0, rh=71.0).severity is Severity.HIGH


def test_airing_does_not_help_when_the_outdoor_air_is_as_wet() -> None:
    result = Room().at(0, rh=62.0, temperature=18.0, outdoor=16.0, outdoor_rh=95.0)
    assert result.state is State.IDLE
    assert result.reason is Reason.NONE
    assert result.severity is Severity.ELEVATED  # still humid, airing just is no cure


def test_a_cold_pane_makes_a_room_due_below_the_humidity_trigger() -> None:
    room = Room(RoomConfig(glass_factor=0.55))
    result = room.at(0, rh=50.0, outdoor=-5.0)
    assert result.climate.humidity < 60
    assert result.state is State.DUE
    assert result.reason is Reason.CONDENSATION
    assert result.severity is Severity.ELEVATED
    assert result.condensation == 2
    assert result.glass_temperature == pytest.approx(-5 + 0.55 * 26)
    # the same air behind ordinary glazing is fine
    assert Room(RoomConfig(glass_factor=0.7)).at(0, rh=50.0, outdoor=-5.0).state is State.IDLE


def test_a_dew_point_well_above_the_pane_is_high() -> None:
    result = Room(RoomConfig(glass_factor=0.55)).at(0, rh=58.0, outdoor=-5.0)
    assert result.condensation == 3
    assert result.severity is Severity.HIGH
    assert result.reason is Reason.CONDENSATION


def test_the_target_keeps_the_dew_point_below_the_pane() -> None:
    cold_pane = Room(RoomConfig(glass_factor=0.5)).at(0, rh=62.0, outdoor=-5.0)
    warm_pane = Room(RoomConfig(glass_factor=0.9)).at(0, rh=62.0, outdoor=-5.0)
    assert cold_pane.target is not None
    assert warm_pane.target is not None
    assert cold_pane.target < warm_pane.target


def test_the_recommended_minutes_follow_the_learned_rate_within_the_limit() -> None:
    slow = Room().at(0, rh=62.0, outdoor=2.0)
    assert slow.minutes == 8  # the seed rate would take longer than the limit at 2 °C
    fast = Room(state=RoomState(Learned(open=Cluster(0.06, 3))))
    result = fast.at(0, rh=62.0, outdoor=2.0)
    assert result.minutes is not None
    assert 3 <= result.minutes < 8


def test_the_recommended_minutes_are_never_below_three() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.5, 3))))
    assert room.at(0, rh=62.0).minutes == 3
    # a room temperature source warmer than the sensor: the target is already met there
    assert room.at(0, rh=61.0, temperature=19.0, room_temperature=23.0).minutes == 3


def test_a_target_the_outdoor_air_cannot_reach_recommends_the_limit() -> None:
    result = Room().at(0, rh=65.0, outdoor=12.0, outdoor_rh=85.0)
    assert result.state is State.DUE
    assert result.target is None
    assert result.minutes == 20
    # the outdoor air itself is wetter than the target
    result = Room().at(0, rh=75.0, temperature=22.0, outdoor=14.0, outdoor_rh=88.0)
    assert result.state is State.DUE
    assert result.target is None


def test_in_mild_weather_the_minutes_are_capped_by_the_last_row() -> None:
    result = Room().at(0, rh=65.0, outdoor=17.0, outdoor_rh=60.0)
    assert result.state is State.DUE
    assert result.minutes == 20


# --- the limit --------------------------------------------------------------------------------


def test_the_limit_follows_the_outdoor_temperature() -> None:
    house = HouseConfig()
    limits = [limit_minutes(house, Learned(), 21.0, t) for t in (-3.0, 0.0, 4.9, 7.0, 12.0, 15.0)]
    assert limits == [6, 8, 8, 12, 20, None]


def test_a_table_without_a_last_row_for_everything_uses_its_last_one() -> None:
    house = HouseConfig(limits=((0.0, 6), (5.0, 8)), open_threshold=15.0)
    assert limit_minutes(house, Learned(), 21.0, 12.0) == 8
    assert HouseConfig().limits[-1][0] == inf


def test_a_room_that_cools_fast_shortens_the_limit_but_never_lengthens_it() -> None:
    house = HouseConfig()
    # 1.5 K in five minutes at 20 K; at 22 K the tolerated 1.5 K are gone a little sooner
    fast = Learned(drop=1.5 / (5 * 20))
    assert limit_minutes(house, fast, 22.0, 0.0) == 4
    slow = Learned(drop=0.0005)
    assert limit_minutes(house, slow, 22.0, 0.0) == 8
    assert limit_minutes(house, Learned(drop=0.0), 22.0, 0.0) == 8
    # never shorter than the minimum airing
    assert limit_minutes(house, Learned(drop=0.1), 22.0, -10.0) == 3
    # a higher tolerated drop allows longer
    assert limit_minutes(HouseConfig(max_drop=2.0), fast, 22.0, 0.0) == 6


# --- windows open -----------------------------------------------------------------------------


def decay(room: Room, minutes: list[float], rate: float, start: float = 7.3) -> list[State]:
    return [room.at(m, excess=start * exp(-rate * m), window=True).state for m in minutes]


def test_due_then_airing_then_close_when_the_target_is_reached() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.06, 3))))
    assert room.at(-1, excess=7.3).state is State.DUE
    opened = room.at(0, excess=7.3, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is WaitingFor.TARGET
    assert opened.minutes is None
    assert opened.remaining_minutes is not None
    assert 3 <= opened.remaining_minutes <= 6
    after = room.at(2, excess=7.3 * exp(-0.12), window=True)
    assert after.state is State.AIRING
    assert after.remaining_minutes is not None
    assert after.remaining_minutes < opened.remaining_minutes
    assert after.target == pytest.approx(opened.target)  # the target stays where it was
    done = room.at(5, excess=7.3 * exp(-0.3), window=True)
    assert done.state is State.CLOSE
    assert done.remaining_minutes == 0
    assert done.waiting_for is None


def test_close_stays_until_the_window_is_closed() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.06, 3))))
    room.at(0, excess=7.3, window=True)
    assert room.at(5, excess=5.0, window=True).state is State.CLOSE
    # the excess wobbles above the target again
    assert room.at(6, excess=6.5, window=True).state is State.CLOSE
    assert room.at(7, excess=6.5).state is State.IDLE


def test_the_target_is_fixed_at_the_room_as_it_was_when_the_window_opened() -> None:
    room = Room()
    opened = room.at(0, excess=7.3, window=True)
    cooled = room.at(2, excess=7.0, temperature=19.0, window=True)
    assert cooled.target == pytest.approx(opened.target)


def test_the_limit_closes_a_room_that_does_not_reach_its_target() -> None:
    room = Room()
    opened = room.at(0, excess=7.3, outdoor=-2.0, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is WaitingFor.LIMIT
    assert opened.remaining_minutes == 6
    assert room.at(5.5, excess=7.2, outdoor=-2.0, window=True).remaining_minutes == 1
    assert room.at(6, excess=7.2, outdoor=-2.0, window=True).state is State.CLOSE


def test_an_unreachable_target_waits_for_the_limit() -> None:
    room = Room()
    opened = room.at(0, rh=65.0, outdoor=12.0, outdoor_rh=85.0, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is WaitingFor.LIMIT
    assert opened.target is None
    assert opened.remaining_minutes == 20
    assert room.at(20, rh=64.0, outdoor=12.0, outdoor_rh=85.0, window=True).state is State.CLOSE


def test_a_window_opened_in_a_dry_room_closes_after_the_minimum() -> None:
    room = Room()
    opened = room.at(0, excess=3.0, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is WaitingFor.MIN_TIME
    assert opened.remaining_minutes == 3
    assert room.at(2.5, excess=3.0, window=True).remaining_minutes == 1
    assert room.at(3, excess=3.0, window=True).state is State.CLOSE


def test_a_target_reached_early_still_waits_for_the_minimum() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.5, 3))))
    opened = room.at(0, excess=7.3, window=True)
    assert opened.waiting_for is WaitingFor.TARGET
    assert opened.remaining_minutes == 3  # the air would be dry sooner
    assert room.at(1, excess=4.0, window=True).waiting_for is WaitingFor.MIN_TIME


def test_in_mild_weather_an_open_window_just_is_open() -> None:
    room = Room()
    result = room.at(0, rh=65.0, outdoor=17.0, outdoor_rh=60.0, window=True)
    assert result.state is State.OPEN
    assert result.remaining_minutes is None
    assert result.waiting_for is None
    assert room.at(60, rh=55.0, outdoor=17.0, outdoor_rh=60.0, window=True).state is State.OPEN
    # the evening cools down: now it has been open long enough
    assert room.at(90, rh=55.0, outdoor=13.0, outdoor_rh=60.0, window=True).state is State.CLOSE


def test_stale_values_never_say_dry_enough() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.06, 3))))
    room.at(0, excess=7.3, window=True)
    stale = room.at(5, excess=4.0, window=True, stale=True)
    assert stale.state is State.AIRING
    assert stale.waiting_for is WaitingFor.LIMIT
    assert room.at(8, excess=4.0, window=True, stale=True).state is State.CLOSE


def test_a_room_without_values_when_the_window_opened_uses_the_current_air() -> None:
    room = Room()
    blind = Inputs(pairs=(), outdoor_temperature=None, outdoor_humidity=None)
    opened = replace(blind, contacts=air(0, window=True).contacts)
    assert step(room.config, room.state, opened, at(0)) is None
    result = room.at(1, excess=7.3, window=True)
    assert result.state is State.AIRING
    assert result.opening is Opening.UNKNOWN
    assert room.at(4, excess=7.0, window=True).opening is Opening.UNKNOWN


# --- after closing ----------------------------------------------------------------------------


def test_a_room_does_not_ask_again_right_after_an_airing() -> None:
    room = Room()
    room.at(0, excess=7.3, window=True)
    room.at(6, excess=7.2, window=True)
    closed = room.at(6.1, excess=7.2)
    assert closed.state is State.IDLE
    assert closed.reason is Reason.HUMIDITY  # still humid, but it just aired
    assert closed.minutes is not None
    assert room.at(20, excess=7.2).state is State.IDLE
    assert room.at(36, excess=7.2).state is State.IDLE
    assert room.at(36.2, excess=7.2).state is State.DUE


def test_a_short_look_out_of_the_window_does_not_pause_the_room() -> None:
    room = Room()
    assert room.at(0, excess=7.3, window=True).state is State.AIRING
    assert room.at(0.5, excess=7.3).state is State.DUE
    assert room.at(3, excess=7.3).state is State.DUE


# --- doors ------------------------------------------------------------------------------------


def test_a_door_counts_as_closed_until_it_has_been_open_five_minutes() -> None:
    room = Room()
    assert room.at(0, excess=7.3, door=True).state is State.DUE
    assert room.at(4.9, excess=7.3, door=True).state is State.DUE
    late = room.at(5, excess=7.2, door=True)
    assert late.state is State.AIRING
    assert late.remaining_minutes == 3  # the limit counts from when the door opened


def test_walking_through_a_door_changes_nothing() -> None:
    room = Room()
    for minute in (0.0, 1.0, 2.0, 10.0):
        assert room.at(minute, excess=7.3, door=True).state is State.DUE
        assert room.at(minute + 0.05, excess=7.3).state is State.DUE
    assert room.state.learned.last is None


def test_a_window_next_to_an_open_door_is_an_airing_at_once() -> None:
    room = Room()
    room.at(0, excess=7.3, door=True)
    assert room.at(1, excess=7.3, door=True, window=True).state is State.AIRING


# --- tilted or open ---------------------------------------------------------------------------


def test_the_opening_is_unknown_for_the_first_minutes() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.05, 2), tilted=Cluster(0.008, 2))))
    states = [room.at(m, excess=7.3 * exp(-0.05 * m), window=True).opening for m in (0, 1, 2, 2.9)]
    assert states == [Opening.UNKNOWN] * 4
    assert room.at(3, excess=7.3 * exp(-0.15), window=True).opening is Opening.OPEN


def test_a_slow_decay_is_a_tilted_window_and_takes_longer() -> None:
    learned = Learned(open=Cluster(0.05, 2), tilted=Cluster(0.008, 2))
    room = Room(state=RoomState(learned))
    for minute in (0.0, 1.0, 2.0, 3.0):
        result = room.at(minute, excess=7.3 * exp(-0.008 * minute), window=True)
    assert result.opening is Opening.TILTED
    assert result.waiting_for is WaitingFor.LIMIT


def test_air_that_does_not_dry_at_all_is_a_tilted_window() -> None:
    room = Room()
    room.at(0, excess=7.3, window=True)
    room.at(2, excess=7.3, window=True)
    assert room.at(3, excess=7.35, window=True).opening is Opening.TILTED


def test_a_room_that_was_dry_when_opened_tells_nothing_about_the_opening() -> None:
    room = Room()
    room.at(0, excess=1.0, window=True)
    assert room.at(4, excess=0.5, window=True).opening is Opening.UNKNOWN


def test_stale_values_tell_nothing_about_the_opening() -> None:
    room = Room()
    room.at(0, excess=7.3, window=True, stale=True)
    room.at(2, excess=6.0, window=True)
    assert room.at(4, excess=5.0, window=True).opening is Opening.UNKNOWN
    room = Room()
    room.at(0, excess=7.3, window=True)
    assert room.at(4, excess=5.0, window=True, stale=True).opening is Opening.UNKNOWN


def test_a_contact_that_knows_tilted_from_open_is_believed() -> None:
    room = Room(state=RoomState(Learned(open=Cluster(0.05, 2), tilted=Cluster(0.008, 2))))
    tilted = room.at(0, excess=7.3, window=True, position=Opening.TILTED)
    assert tilted.opening is Opening.TILTED
    # however fast the air dries
    assert room.at(4, excess=4.0, window=True, position=Opening.TILTED).opening is Opening.TILTED
    assert room.at(5, excess=4.0, window=True, position=Opening.OPEN).opening is Opening.OPEN


def test_readings_older_than_ten_minutes_are_stale() -> None:
    inputs = air(0)
    assert measure(inputs, at(10)).fresh  # type: ignore[union-attr]
    assert not measure(inputs, at(10) + timedelta(seconds=1)).fresh  # type: ignore[union-attr]
