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
from tests.python.engine.support import Room, air, at, learned

# --- the room's air ---------------------------------------------------------------------------


def test_a_room_without_values_on_either_side_concludes_nothing() -> None:
    inputs = air(0)
    assert measure(replace(inputs, outdoor_temperature=None), at(0)) is None
    assert measure(replace(inputs, outdoor_humidity=None), at(0)) is None
    assert measure(replace(inputs, pairs=()), at(0)) is None
    half = Pair(Reading(21.0, at(0)), None)
    assert measure(replace(inputs, pairs=(half,)), at(0)) is None
    assert step(RoomConfig(), RoomState(), replace(inputs, pairs=(half,)), at(0)) is None


def test_values_no_sensor_can_measure_are_no_values() -> None:
    inputs = air(0)
    for humidity in (0.0, -5.0, 120.0):
        pair = Pair(Reading(21.0, at(0)), Reading(humidity, at(0)))
        assert measure(replace(inputs, pairs=(pair,)), at(0)) is None
        assert measure(replace(inputs, outdoor_humidity=Reading(humidity, at(0))), at(0)) is None
    for temperature in (-127.0, 85.0):
        pair = Pair(Reading(temperature, at(0)), Reading(50.0, at(0)))
        assert measure(replace(inputs, pairs=(pair,)), at(0)) is None
        broken = replace(inputs, outdoor_temperature=Reading(temperature, at(0)))
        assert measure(broken, at(0)) is None
    # a room temperature source that reports nonsense falls back to the sensors
    climate = measure(replace(inputs, room_temperature=Reading(-127.0, at(0))), at(0))
    assert climate is not None
    assert climate.temperature == 21.0


def test_a_humidity_a_little_above_saturation_counts_as_saturated() -> None:
    pair = Pair(Reading(21.0, at(0)), Reading(100.4, at(0)))
    climate = measure(replace(air(0), pairs=(pair,)), at(0))
    assert climate is not None
    assert climate.humidity == 100.0
    assert climate.dew_point == pytest.approx(21.0)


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


def test_a_sensor_that_went_quiet_still_decides_if_it_is_the_wettest() -> None:
    quiet = Pair(Reading(20.0, at(-30)), Reading(66.0, at(-30)))
    busy = Pair(Reading(21.0, at(-1)), Reading(50.0, at(-3)))
    climate = measure(replace(air(0), pairs=(quiet, busy)), at(0))
    assert climate is not None
    assert climate.humidity == 66.0
    assert climate.absolute_humidity == pytest.approx(absolute_humidity(20.0, 66.0))
    assert climate.at == at(-30)
    assert not climate.fresh  # the pair that decides has not reported lately
    # the other way round the wettest is the one that reports
    climate = measure(
        replace(air(0), pairs=(replace(quiet, humidity=Reading(40.0, at(-30))), busy)), at(0)
    )
    assert climate is not None
    assert climate.fresh
    assert climate.at == at(-1)


def test_a_room_does_not_flap_when_its_wettest_sensor_goes_quiet() -> None:
    quiet = Pair(Reading(20.0, at(0)), Reading(66.0, at(0)))
    room = Room()
    states = []
    for minute in range(0, 61, 5):
        busy = Pair(Reading(21.0, at(minute)), Reading(50.0, at(minute)))
        inputs = replace(air(minute), pairs=(quiet, busy))
        result = step(room.config, room.state, inputs, at(minute))
        assert result is not None
        states.append(result.state)
    assert set(states) == {State.DUE}


def test_a_quiet_sensor_does_not_look_like_air_drying() -> None:
    quiet = Pair(Reading(20.0, at(0)), Reading(66.0, at(0)))
    room = Room()
    for minute in range(18):
        busy = Pair(Reading(21.0, at(minute)), Reading(50.0, at(minute)))
        inputs = replace(air(minute, window=minute < 15), pairs=(quiet, busy))
        step(room.config, room.state, inputs, at(minute))
    last = room.last()
    assert last is not None
    assert last.rate is None  # nothing changed in the room, so nothing is learned
    assert room.state.learned.sessions == 0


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
    fast = Room(state=RoomState(learned(open=Cluster(0.06, 3))))
    result = fast.at(0, rh=62.0, outdoor=2.0)
    assert result.minutes is not None
    assert 3 <= result.minutes < 8


def test_the_recommended_minutes_are_never_below_three() -> None:
    room = Room(state=RoomState(learned(open=Cluster(0.5, 3))))
    assert room.at(0, rh=62.0).minutes == 3


def test_a_sensor_on_a_cold_wall_gets_a_target_it_has_not_met_already() -> None:
    # The hygrometer reads 62 % at 18 °C; the thermostat says the room has 21 °C. The same water
    # is only 51 % at 21 °C – a target computed there would be met before the window opens.
    room = Room()
    due = room.at(0, rh=62.0, temperature=18.0, room_temperature=21.0)
    assert due.state is State.DUE
    assert due.target is not None
    assert due.target < due.climate.absolute_humidity
    assert due.target < absolute_humidity(18.0, 55.0)  # 55 % where it is measured, and the rebound
    opened = room.at(1, rh=62.0, temperature=18.0, room_temperature=21.0, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is not WaitingFor.MIN_TIME
    assert (
        room.at(5, rh=61.0, temperature=18.0, room_temperature=21.0, window=True).state
        is State.AIRING
    )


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
    assert limits == [6, 8, 8, 12, 20, 20]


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
    # However fast the air at the sensor cools: never below half of what the weather allows.
    # (It cools fastest at first, so short airings make a room look ever colder.)
    assert [limit_minutes(house, Learned(drop=0.1), 22.0, t) for t in (-10.0, 2.0, 7.0, 12.0)] == [
        3,
        4,
        6,
        10,
    ]
    # a higher tolerated drop allows longer
    assert limit_minutes(HouseConfig(max_drop=2.0), fast, 22.0, 0.0) == 6


# --- windows open -----------------------------------------------------------------------------


def decay(room: Room, minutes: list[float], rate: float, start: float = 7.3) -> list[State]:
    return [room.at(m, excess=start * exp(-rate * m), window=True).state for m in minutes]


def test_due_then_airing_then_close_when_the_target_is_reached() -> None:
    room = Room(state=RoomState(learned(open=Cluster(0.06, 3))))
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
    room = Room(state=RoomState(learned(open=Cluster(0.06, 3))))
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
    opened = room.at(0, rh=63.0, outdoor=-2.0, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is WaitingFor.LIMIT
    assert opened.remaining_minutes == 6
    assert room.at(5.5, rh=62.5, outdoor=-2.0, window=True).remaining_minutes == 1
    assert room.at(6, rh=62.5, outdoor=-2.0, window=True).state is State.CLOSE


def test_an_unreachable_target_waits_for_the_limit() -> None:
    room = Room()
    opened = room.at(0, rh=65.0, outdoor=12.0, outdoor_rh=85.0, window=True)
    assert opened.state is State.AIRING
    assert opened.waiting_for is WaitingFor.LIMIT
    assert opened.target is None
    assert opened.remaining_minutes == 20
    assert room.at(20, rh=64.0, outdoor=12.0, outdoor_rh=85.0, window=True).state is State.CLOSE


def test_a_window_opened_in_a_room_that_needs_no_airing_is_just_open() -> None:
    room = Room()
    opened = room.at(0, rh=49.0, window=True)
    assert opened.state is State.OPEN
    assert opened.remaining_minutes is None
    assert opened.waiting_for is None
    assert opened.target is None
    # no countdown after the minimum, none after the limit, never "close"
    states = {room.at(m, rh=48.0, window=True).state for m in (2.0, 3.0, 4.0, 8.0, 30.0, 120.0)}
    assert states == {State.OPEN}
    assert room.at(121, rh=48.0).state is State.IDLE


def test_a_room_between_target_and_trigger_needs_no_airing_either() -> None:
    # 58 % is above the 55 % an airing aims for, but the room did not ask for one: it says
    # "no airing needed" while closed, so an open window gets no instructions.
    room = Room()
    assert room.at(0, rh=58.0).state is State.IDLE
    assert room.at(1, rh=58.0, window=True).state is State.OPEN
    assert room.at(9, rh=57.0, window=True).state is State.OPEN


def test_a_room_that_turns_humid_with_the_window_open_gets_its_minutes_from_then() -> None:
    # A shower with the bathroom window open: the countdown starts when the room becomes
    # humid, not a "close" at once because the window has been open for a while.
    room = Room()
    assert room.at(0, rh=50.0, window=True).state is State.OPEN
    assert room.at(20, rh=55.0, window=True).state is State.OPEN
    humid = room.at(21, rh=66.0, window=True)
    assert humid.state is State.AIRING
    assert humid.remaining_minutes == 8  # the whole limit at 0 °C
    assert humid.waiting_for is WaitingFor.LIMIT
    assert room.at(25, rh=64.0, window=True).remaining_minutes == 4
    done = room.at(29, rh=63.0, window=True)
    assert done.state is State.CLOSE
    # and once it was an airing it stays one: no dropping back to "open" as the room dries
    assert room.at(30, rh=50.0, window=True).state is State.CLOSE


def test_a_room_that_turned_humid_with_the_window_open_aims_as_low_as_any_other() -> None:
    # The target comes from the humid air, not from the dry air the window was opened in:
    # the room must not be told to close while it is still humid.
    opened_after = Room(state=RoomState(learned(open=Cluster(0.2, 3))))
    opened_after.at(20, rh=70.0)
    reference = opened_after.at(21, rh=70.0, window=True)

    room = Room(state=RoomState(learned(open=Cluster(0.2, 3))))
    room.at(0, rh=40.0, window=True)
    room.at(20, rh=62.0, window=True)  # the shower starts …
    shower = room.at(21, rh=70.0, window=True)  # … and the room gets wetter still
    assert shower.state is State.AIRING
    assert shower.waiting_for is WaitingFor.TARGET
    assert shower.target == pytest.approx(reference.target)
    assert shower.target is not None
    assert shower.target < absolute_humidity(21.0, 55.0)
    # still humid three minutes on: not "close"
    assert room.at(24, rh=64.0, window=True).state is State.AIRING
    assert room.at(25, rh=58.0, window=True).state is State.AIRING
    assert room.at(26, rh=50.0, window=True).state is State.AIRING  # below 55 %: the rebound
    assert room.at(27, rh=47.0, window=True).state is State.CLOSE


def test_a_single_humid_reading_does_not_turn_an_open_window_into_an_airing() -> None:
    room = Room()
    assert room.at(0, rh=45.0, window=True).state is State.OPEN
    assert room.at(30, rh=45.0, window=True).state is State.OPEN
    assert room.at(31, rh=60.5, window=True).state is State.AIRING  # one stray reading
    states = {room.at(m, rh=45.0, window=True).state for m in (32.0, 35.0, 60.0, 120.0)}
    assert states == {State.OPEN}


def test_a_stray_reading_is_undone_by_the_next_report_however_late_it_comes() -> None:
    # Battery sensors can stay silent for many minutes. Until the next report the room cannot
    # know better; when it comes and shows no reason, the airing never was one – also if the
    # limit has run out in the meantime and the room said "close".
    room = Room()
    room.at(0, rh=45.0, window=True)
    room.at(31, rh=60.5, window=True)
    waiting = [room.at(m, rh=60.5, window=True, stale=True).state for m in (33.0, 36.0, 39.5)]
    assert waiting == [State.AIRING, State.AIRING, State.CLOSE]
    assert room.at(45, rh=45.0, window=True).state is State.OPEN
    assert room.at(120, rh=45.0, window=True).state is State.OPEN


def test_a_second_humid_report_settles_that_it_is_an_airing() -> None:
    room = Room()
    room.at(0, rh=45.0, window=True)
    room.at(31, rh=61.0, window=True)
    room.at(32, rh=64.0, window=True)  # the shower is real
    assert room.at(33, rh=45.0, window=True).state is State.AIRING  # dry again, but it was one
    assert room.at(34, rh=45.0, window=True).state is State.CLOSE


def test_a_room_that_was_due_when_its_window_opened_keeps_its_airing_however_fast_it_dries() -> (
    None
):
    room = Room()
    assert room.at(0, rh=61.0, window=True).state is State.AIRING
    assert room.at(1, rh=45.0, window=True).state is State.AIRING
    assert room.at(3, rh=45.0, window=True).state is State.CLOSE
    # the same for a room whose sensors only spoke up half a minute after the opening
    room = Room()
    blind = Inputs(pairs=(), outdoor_temperature=None, outdoor_humidity=None)
    opened = replace(blind, contacts=air(0, window=True).contacts)
    assert step(room.config, room.state, opened, at(0)) is None
    assert room.at(0.5, rh=61.0, window=True).state is State.AIRING
    assert room.at(2, rh=45.0, window=True).state is State.AIRING
    assert room.at(4, rh=45.0, window=True).state is State.CLOSE


def test_an_airing_keeps_aiming_for_the_room_as_it_was_before_the_sensor_cooled() -> None:
    # Three minutes into an airing someone starts cooking: the air gets wetter. Whether the
    # sensor has cooled by then must not matter for where the airing aims.
    weather = {"outdoor": 7.0, "window": True}
    warm, cooled = Room(), Room()
    for room in (warm, cooled):
        room.at(0, rh=62.0, **weather)
    same_water = warm.at(3, excess=5.5, temperature=21.0, **weather)
    at_a_cold_sensor = cooled.at(3, excess=5.5, temperature=18.0, **weather)
    assert at_a_cold_sensor.target == pytest.approx(same_water.target)
    assert at_a_cold_sensor.waiting_for is same_water.waiting_for


def test_a_late_airing_aims_for_the_warm_room_too() -> None:
    # The window has been open for twenty minutes and the sensor reads 16 °C when the shower
    # starts. The target is what the room should read once it is warm again – the same as if
    # the window had been opened after the shower.
    opened_after = Room()
    opened_after.at(20, excess=9.0)
    reference = opened_after.at(21, excess=9.0, window=True)

    room = Room()
    room.at(0, rh=45.0, window=True)
    room.at(20, excess=9.0, temperature=16.0, window=True)
    late = room.at(21, excess=9.0, temperature=16.0, window=True)
    assert late.state is State.AIRING
    assert late.target == pytest.approx(reference.target)


def test_a_window_left_open_for_hours_is_judged_by_what_is_measured() -> None:
    # A tilted window through a winter night: the room itself cools, and with it the pane.
    room = Room(RoomConfig(glass_factor=0.55))
    room.at(0, rh=50.0, temperature=20.0, window=True)
    morning = room.at(480, rh=74.0, temperature=15.0, window=True)
    assert morning.condensation == 3
    assert morning.severity is Severity.HIGH
    assert morning.glass_temperature == pytest.approx(0.55 * 15.0)
    # and a summer day on which the room warms up with its window open is not humid for that
    room = Room()
    room.at(0, rh=55.0, temperature=20.0, outdoor=18.0, window=True)
    noon = room.at(300, rh=55.0, temperature=26.0, outdoor=24.0, window=True)
    assert noon.severity is Severity.OK


def test_a_migrated_dry_session_never_aims_above_its_target() -> None:
    # A session carried over from the version that counted down for every window.
    room = Room()
    room.at(0, rh=40.0, window=True)
    session = room.session()
    assert session is not None
    session.needed_at, session.settled = session.opened_at, True
    result = room.at(1, rh=40.0, window=True)
    assert result.target is not None
    assert result.target <= absolute_humidity(21.0, 55.0) + 1e-9


def test_a_shower_after_an_undone_stray_reading_is_a_full_airing() -> None:
    room = Room()
    room.at(0, rh=45.0, window=True)
    room.at(31, rh=60.5, window=True)
    assert room.at(40, rh=60.5, window=True, stale=True).state is State.CLOSE
    assert room.at(45, rh=45.0, window=True).state is State.OPEN
    shower = room.at(60, rh=70.0, window=True)
    assert shower.state is State.AIRING
    assert shower.remaining_minutes == 8


def test_after_a_shower_with_the_window_open_the_opening_is_judged_from_the_wet_air() -> None:
    known = learned(open=Cluster(0.2, 3), tilted=Cluster(0.03, 2))
    room = Room(state=RoomState(known))
    room.at(0, rh=45.0, outdoor=5.0, window=True)
    for minute in range(1, 20):
        room.at(float(minute), rh=45.0, outdoor=5.0, window=True)
    room.at(20, rh=62.0, outdoor=5.0, window=True)  # the shower starts …
    room.at(21, rh=70.0, outdoor=5.0, window=True)
    room.at(22, rh=78.0, outdoor=5.0, window=True)  # … and this is as wet as it gets
    # Drying is measured from the wettest air: four minutes after the room turned humid, but
    # only two after the peak, it is too early to say.
    assert room.at(24, rh=70.0, outdoor=5.0, window=True).opening is Opening.UNKNOWN
    # Three minutes after the peak and drying fast: wide open – not "tilted" because the air
    # is wetter than when the window was opened.
    assert room.at(25, rh=62.0, outdoor=5.0, window=True).opening is Opening.OPEN


def test_a_room_that_turns_humid_between_closing_and_reopening_counts_from_the_reopening() -> None:
    room = Room()
    room.at(0, rh=45.0, window=True)
    room.at(5, rh=45.0)  # closed; the session is not over for two more minutes
    assert room.at(5.5, rh=63.0).state is State.IDLE  # humid now, but it was just aired
    reopened = room.at(6.5, rh=63.0, window=True)
    assert reopened.state is State.AIRING
    assert reopened.remaining_minutes == 8


def test_a_room_in_its_pause_after_an_airing_still_counts_down_when_opened_again() -> None:
    room = Room()
    room.at(0, rh=63.0, window=True)
    room.at(6, rh=62.0)
    assert room.at(15, rh=62.0).state is State.IDLE  # it just aired, but it is still humid
    again = room.at(16, rh=62.0, window=True)
    assert again.state is State.AIRING
    assert again.remaining_minutes == 8


def test_a_humid_room_opened_in_mild_weather_closes_when_it_turns_cold() -> None:
    room = Room()
    assert room.at(0, rh=65.0, outdoor=17.0, outdoor_rh=60.0, window=True).state is State.OPEN
    assert room.at(90, rh=55.0, outdoor=13.0, outdoor_rh=60.0, window=True).state is State.CLOSE
    # a room that needed nothing stays open when it turns cold
    room = Room()
    assert room.at(0, rh=50.0, outdoor=17.0, outdoor_rh=60.0, window=True).state is State.OPEN
    assert room.at(90, rh=50.0, outdoor=13.0, outdoor_rh=60.0, window=True).state is State.OPEN


def test_a_target_reached_early_still_waits_for_the_minimum() -> None:
    room = Room(state=RoomState(learned(open=Cluster(0.5, 3))))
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
    room = Room(state=RoomState(learned(open=Cluster(0.06, 3))))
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
    assert result.remaining_minutes == 8  # counted from the first air it saw
    assert result.opening is Opening.UNKNOWN
    assert room.at(4, excess=7.0, window=True).opening is Opening.OPEN  # and judged from it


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
    room = Room(state=RoomState(learned(open=Cluster(0.05, 2), tilted=Cluster(0.008, 2))))
    states = [room.at(m, excess=7.3 * exp(-0.05 * m), window=True).opening for m in (0, 1, 2, 2.9)]
    assert states == [Opening.UNKNOWN] * 4
    assert room.at(3, excess=7.3 * exp(-0.15), window=True).opening is Opening.OPEN


def test_a_slow_decay_is_a_tilted_window_and_takes_longer() -> None:
    room = Room(state=RoomState(learned(open=Cluster(0.05, 2), tilted=Cluster(0.008, 2))))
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


def test_without_a_fresh_sample_the_opening_stays_unknown() -> None:
    room = Room()
    room.at(0, excess=7.3, window=True)
    assert room.at(4, excess=5.0, window=True, stale=True).opening is Opening.UNKNOWN


def test_a_sample_from_the_first_minutes_says_nothing_about_the_opening() -> None:
    # Sensors lag: a report a minute after opening still shows the air from before.
    room = Room()
    room.at(0, excess=7.3, window=True)
    room.at(1, excess=7.3, window=True)
    assert room.at(4, excess=7.3, window=True, stale=True).opening is Opening.UNKNOWN
    assert room.at(4.5, excess=7.3, window=True).opening is Opening.TILTED


def test_a_room_that_was_quiet_before_opening_still_tells_the_opening() -> None:
    room = Room()
    room.at(0, excess=7.3, window=True, stale=True)
    room.at(2, excess=6.0, window=True)
    assert room.at(4, excess=5.0, window=True).opening is Opening.OPEN


def test_a_contact_that_knows_tilted_from_open_is_believed() -> None:
    room = Room(state=RoomState(learned(open=Cluster(0.05, 2), tilted=Cluster(0.008, 2))))
    tilted = room.at(0, excess=7.3, window=True, position=Opening.TILTED)
    assert tilted.opening is Opening.TILTED
    # however fast the air dries
    assert room.at(4, excess=4.0, window=True, position=Opening.TILTED).opening is Opening.TILTED
    assert room.at(5, excess=4.0, window=True, position=Opening.OPEN).opening is Opening.OPEN


def test_readings_older_than_ten_minutes_are_stale() -> None:
    inputs = air(0)
    assert measure(inputs, at(10)).fresh  # type: ignore[union-attr]
    assert not measure(inputs, at(10) + timedelta(seconds=1)).fresh  # type: ignore[union-attr]


# --- thresholds are held ------------------------------------------------------------------------


def test_a_humidity_resting_on_the_trigger_does_not_flip_the_room() -> None:
    room = Room()
    assert room.at(0, rh=59.9).state is State.IDLE
    states = [room.at(m, rh=rh).state for m, rh in enumerate((60.0, 59.9, 60.1, 59.0, 58.1), 1)]
    assert states == [State.DUE] * 5
    assert room.at(6, rh=57.9).state is State.IDLE
    assert room.at(7, rh=59.9).state is State.IDLE  # and it takes the trigger to be due again


def test_a_target_close_to_the_trigger_still_ends_the_reason_when_reached() -> None:
    config = RoomConfig(house=HouseConfig(rh_trigger=60.0, rh_target=59.0))
    room = Room(config)
    assert room.at(0, rh=60.0).state is State.DUE
    assert room.at(1, rh=59.5).state is State.DUE
    assert room.at(2, rh=59.0).state is State.IDLE


def test_a_dew_point_resting_on_the_pane_does_not_flip_the_risk() -> None:
    # 21 °C inside, -5 °C outside, factor 0.55: the pane has 9.3 °C
    room = Room(RoomConfig(glass_factor=0.55))
    assert room.at(0, rh=46.0, outdoor=-5.0).condensation == 0  # dew point 9.0 °C
    assert room.at(1, rh=47.5, outdoor=-5.0).condensation == 2  # 9.4 °C
    assert room.at(2, rh=46.5, outdoor=-5.0).condensation == 2  # 9.1 °C: within the band
    assert room.at(3, rh=45.0, outdoor=-5.0).condensation == 0  # 8.6 °C


def test_an_excess_resting_on_the_minimum_does_not_flip_the_room() -> None:
    room = Room()
    weather = {"temperature": 18.0, "outdoor": 14.0}
    reasons = [
        room.at(m, excess=e, outdoor_rh=95.0, **weather).reason
        for m, e in enumerate((1.4, 1.5, 1.4, 1.31, 1.29, 1.4))
    ]
    assert room.at(9, excess=1.5, outdoor_rh=95.0, **weather).climate.humidity >= 60
    assert reasons == [
        Reason.NONE,
        Reason.HUMIDITY,
        Reason.HUMIDITY,
        Reason.HUMIDITY,
        Reason.NONE,
        Reason.NONE,
    ]


def test_an_outdoor_temperature_resting_on_the_threshold_does_not_flip_an_open_window() -> None:
    room = Room()
    states = [
        room.at(m, rh=65.0, outdoor=t, outdoor_rh=60.0, window=True).state
        for m, t in enumerate((14.9, 15.0, 14.9, 14.1, 13.9, 14.9))
    ]
    assert states == [
        State.AIRING,
        State.OPEN,
        State.OPEN,
        State.OPEN,
        State.AIRING,
        State.AIRING,
    ]


def test_a_very_humid_room_does_not_flip_between_elevated_and_high() -> None:
    room = Room()
    levels = [room.at(m, rh=rh).severity for m, rh in enumerate((69.9, 70.0, 69.9, 68.1, 67.9))]
    assert levels == [
        Severity.ELEVATED,
        Severity.HIGH,
        Severity.HIGH,
        Severity.HIGH,
        Severity.ELEVATED,
    ]


def test_a_dew_point_far_above_the_pane_does_not_flip_the_stage() -> None:
    # 21 °C inside, -5 °C outside, factor 0.55: the pane has 9.3 °C; stage 3 from 11.3 °C
    room = Room(RoomConfig(glass_factor=0.55))
    stages = [
        room.at(m, rh=rh, outdoor=-5.0).condensation
        for m, rh in enumerate((53.0, 54.0, 53.0, 52.3, 51.0))  # dew points 11.1 … 11.4 … 10.5
    ]
    assert stages == [2, 3, 3, 3, 2]


# --- airing that does not help ------------------------------------------------------------------


def test_a_window_open_to_wetter_air_is_not_an_airing() -> None:
    # A rainy autumn day: the outdoor air holds more water than the room's. Airing gains
    # nothing, so there is nothing to count down.
    room = Room()
    weather = {"temperature": 21.0, "outdoor": 14.0, "outdoor_rh": 95.0}
    opened = room.at(0, rh=62.0, window=True, **weather)
    assert opened.climate.excess < 1.5
    assert opened.state is State.OPEN
    assert room.at(30, rh=63.0, window=True, **weather).state is State.OPEN


def test_an_airing_ends_when_the_room_is_as_dry_as_the_outdoor_air_lets_it() -> None:
    # The target is out of reach, but for a while the outdoor air is still the drier one.
    room = Room()
    weather = {"temperature": 20.0, "outdoor": 12.0, "outdoor_rh": 85.0}
    opened = room.at(0, excess=2.8, window=True, **weather)
    assert opened.target is None
    assert opened.waiting_for is WaitingFor.LIMIT
    assert room.at(5, excess=1.6, window=True, **weather).state is State.AIRING
    assert room.at(6, excess=1.2, window=True, **weather).state is State.CLOSE
