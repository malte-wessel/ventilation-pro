"""A room at one moment: its air, whether it needs airing, and when the window can close."""

from __future__ import annotations

from datetime import datetime
from math import ceil, floor, log
from typing import NamedTuple

from .learn import MAX_RISE, classify, cluster_rate, rate_at, reference_rate
from .model import (
    CONDENSATION_HIGH,
    DEW_BAND,
    DUE_PAUSE,
    EXCESS_BAND,
    MAX_AGE,
    MAX_HUMIDITY,
    MILD_BAND,
    MIN_AIRING,
    MIN_DELTA,
    MIN_LIMIT_SHARE,
    MIN_START,
    MIN_TARGET,
    OPENING_AFTER,
    RH_BAND,
    RH_HIGH,
    SEED_REBOUND,
    TEMPERATURE_RANGE,
    Climate,
    Evaluation,
    HouseConfig,
    Inputs,
    Learned,
    Opening,
    Reading,
    Reason,
    RoomConfig,
    RoomState,
    Session,
    Severity,
    State,
    WaitingFor,
)
from .psychro import absolute_humidity, dew_point, glass_temperature, saturation_pressure
from .session import advance

_MIN_MINUTES = MIN_AIRING.total_seconds() / 60


def _temperature(reading: Reading | None) -> Reading | None:
    """Return a temperature reading if it is one a sensor can measure, not an error value."""
    low, high = TEMPERATURE_RANGE
    return reading if reading is not None and low <= reading.value <= high else None


def _humidity(reading: Reading | None) -> Reading | None:
    """Return a humidity reading if it is plausible; a little above 100 % counts as 100 %."""
    if reading is None or not 0 < reading.value <= MAX_HUMIDITY:
        return None
    return Reading(min(reading.value, 100.0), reading.at)


def outdoor_absolute_humidity(
    temperature: Reading | None, humidity: Reading | None
) -> float | None:
    """Return the water in the outdoor air in g/m³; None without plausible values."""
    temperature, humidity = _temperature(temperature), _humidity(humidity)
    if temperature is None or humidity is None:
        return None
    return absolute_humidity(temperature.value, humidity.value)


def measure(inputs: Inputs, now: datetime) -> Climate | None:
    """Return the room's air against the outdoor air; None while a side has no values.

    Every sensor pair with values counts, however long ago it reported: sensors that report only
    changes stay silent in a quiet room. The wettest spot decides, as a hygrometer in the worst
    corner would, and the air is fresh if that pair reported lately. Nothing is learned from air
    that is not fresh.
    """
    outdoor = outdoor_absolute_humidity(inputs.outdoor_temperature, inputs.outdoor_humidity)
    pairs = [
        (pair_temperature, pair_humidity)
        for pair in inputs.pairs
        if (pair_temperature := _temperature(pair.temperature)) is not None
        and (pair_humidity := _humidity(pair.humidity)) is not None
    ]
    if outdoor is None or inputs.outdoor_temperature is None or not pairs:
        return None
    wettest = max(pairs, key=lambda pair: absolute_humidity(pair[0].value, pair[1].value))
    reported = max(wettest[0].at, wettest[1].at)
    source = _temperature(inputs.room_temperature)
    temperature = (
        source.value if source is not None else sum(pair[0].value for pair in pairs) / len(pairs)
    )
    return Climate(
        at=reported,
        temperature=temperature,
        humidity=max(pair[1].value for pair in pairs),
        absolute_humidity=absolute_humidity(wettest[0].value, wettest[1].value),
        dew_point=dew_point(wettest[0].value, wettest[1].value),
        outdoor_temperature=inputs.outdoor_temperature.value,
        outdoor_absolute_humidity=outdoor,
        fresh=now - reported <= MAX_AGE,
    )


def limit_minutes(
    house: HouseConfig, learned: Learned, room_temperature: float, outdoor: float
) -> int:
    """Return the longest airing in minutes.

    The table by outdoor temperature, shortened – never lengthened – by how fast the room cools,
    but not below MIN_LIMIT_SHARE of the table's value.
    """
    limit = next(
        (minutes for below, minutes in house.limits if outdoor < below), house.limits[-1][1]
    )
    if learned.drop:
        comfort = house.max_drop / (learned.drop * max(room_temperature - outdoor, MIN_DELTA))
        limit = max(min(limit, floor(comfort)), ceil(limit * MIN_LIMIT_SHARE))
    return max(limit, floor(_MIN_MINUTES))


def end_excess(
    config: RoomConfig, learned: Learned, climate: Climate, start: Climate, glass: float
) -> float | None:
    """Return the excess at which an airing has done its job; None if airing cannot get there.

    The room is aired enough when its highest relative humidity would read the target, and when
    the dew point lies a margin below the pane. Both are taken relative to the air at the
    `start` of the airing, measured where it was measured: the same water reads as a different
    relative humidity at another temperature, so a target computed for the room's temperature
    could already be met at a sensor on a cold wall that still reads humid.

    Part of the removed moisture comes back from walls and furniture, so the airing has to go
    below the target by that share.
    """
    house = config.house
    by_humidity = house.rh_target / start.humidity
    by_dew_point = saturation_pressure(glass - house.dew_margin) / saturation_pressure(
        start.dew_point
    )
    target = (
        start.absolute_humidity * min(by_humidity, by_dew_point) - climate.outdoor_absolute_humidity
    )
    if target < MIN_TARGET:
        return None
    share = SEED_REBOUND if learned.rebound is None else learned.rebound
    end = (target - share * start.excess) / (1 - share)
    return end if end > MIN_TARGET else None


def _opening(learned: Learned, session: Session, now: datetime) -> Opening:
    """Tell how the windows are open: from contact and covers, else from how fast the air dries."""
    if session.now is not Opening.UNKNOWN:
        return session.now
    # Measured from the wettest air of the airing: a room that turned humid with its window
    # already open has not been drying since the window opened.
    reference = session.aim or session.start
    latest = next((sample for sample in reversed(session.samples) if sample.fresh), None)
    if reference is None or latest is None or reference.excess < MIN_START:
        return Opening.UNKNOWN
    since = max(reference.at, session.needed_at or session.opened_at)
    if now - since < MIN_AIRING or latest.at - since < OPENING_AFTER:
        return Opening.UNKNOWN  # too early: the sensors lag
    if latest.excess >= reference.excess:
        return Opening.TILTED  # no drier after minutes: hardly any exchange
    minutes = (latest.at - since).total_seconds() / 60
    observed = log(reference.excess / max(latest.excess, MIN_TARGET)) / minutes
    delta = reference.temperature - reference.outdoor_temperature
    return classify(learned, reference_rate(observed, delta), session.count)


class _Air(NamedTuple):
    """How the room's air is, whatever the windows do."""

    climate: Climate
    inputs: Inputs
    helps: bool
    reason: Reason
    severity: Severity
    condensation: int
    glass: float


def _hold(held: bool, *, on: bool, off: bool) -> bool:  # noqa: FBT001 – the value so far
    """Switch on at one threshold and off at another; in between keep what it was."""
    return on or (held and not off)


def _glass(config: RoomConfig, inputs: Inputs, room_temperature: float, outdoor: float) -> float:
    """Estimate the coldest pane; behind closed covers it is warmer, if the room says how much."""
    factor = config.glass_factor
    if inputs.covered and config.glass_factor_covered is not None:
        factor = config.glass_factor_covered
    return glass_temperature(outdoor, room_temperature, factor)


def _assess(config: RoomConfig, state: RoomState, inputs: Inputs, climate: Climate) -> _Air:
    """Judge the air, and remember on which side of each threshold the room is."""
    house = config.house
    glass = _glass(config, inputs, climate.temperature, climate.outdoor_temperature)
    above_glass = climate.dew_point - glass
    state.humid = _hold(
        state.humid,
        on=climate.humidity >= house.rh_trigger,
        # At the latest at the target: an airing that reached it has to end the reason for it.
        off=climate.humidity < house.rh_trigger - RH_BAND or climate.humidity <= house.rh_target,
    )
    state.condensing = _hold(
        state.condensing,
        on=above_glass >= 0,
        off=above_glass <= -min(DEW_BAND, house.dew_margin),
    )
    # Airing helps only while the room's air holds clearly more water than the outdoor air.
    state.helps = _hold(
        state.helps,
        on=climate.excess >= house.delta_min,
        off=climate.excess < house.delta_min - EXCESS_BAND,
    )
    state.very_humid = _hold(
        state.very_humid,
        on=climate.humidity >= RH_HIGH,
        off=climate.humidity < RH_HIGH - RH_BAND,
    )
    state.dripping = _hold(
        state.dripping,
        on=above_glass >= CONDENSATION_HIGH,
        off=above_glass < CONDENSATION_HIGH - DEW_BAND,
    )
    condensation = 3 if state.dripping else 2 if state.condensing else 0
    if state.dripping or state.very_humid:
        severity = Severity.HIGH
    elif condensation or state.humid:
        severity = Severity.ELEVATED
    else:
        severity = Severity.OK
    if not state.helps or not (state.humid or condensation):
        reason = Reason.NONE
    else:
        reason = Reason.CONDENSATION if condensation else Reason.HUMIDITY
    return _Air(climate, inputs, state.helps, reason, severity, condensation, glass)


def _result(  # noqa: PLR0913 – one keyword per published value
    air: _Air,
    state: State,
    *,
    minutes: int | None = None,
    remaining: int | None = None,
    waiting_for: WaitingFor | None = None,
    end: float | None = None,
    opening: Opening = Opening.UNKNOWN,
) -> Evaluation:
    return Evaluation(
        state=state,
        reason=air.reason,
        severity=air.severity,
        minutes=minutes,
        remaining_minutes=remaining,
        waiting_for=waiting_for,
        target=None if end is None else air.climate.outdoor_absolute_humidity + end,
        opening=opening,
        condensation=air.condensation,
        glass_temperature=air.glass,
        climate=air.climate,
    )


def _closed(config: RoomConfig, state: RoomState, air: _Air, now: datetime) -> Evaluation:
    """Tell whether an airing is due, and how long it would take with the windows wide open."""
    if air.reason is Reason.NONE:
        return _result(air, State.IDLE)
    learned, climate = state.learned, air.climate
    delta = climate.temperature - climate.outdoor_temperature
    limit = limit_minutes(config.house, learned, climate.temperature, climate.outdoor_temperature)
    end = end_excess(config, learned, climate, climate, air.glass)
    minutes = limit
    if end is not None:
        rate = rate_at(cluster_rate(learned, Opening.OPEN, air.inputs.windows), delta)
        needed = ceil(log(max(climate.excess / end, 1.0)) / rate)
        minutes = min(max(needed, floor(_MIN_MINUTES)), limit)
    session = state.session
    # Also in the minutes before a closed session ends – unless it was only a pass-through.
    just_aired = (
        session is not None and session.closed_at is not None and session.counts(now)
    ) or (state.closed_at is not None and now - state.closed_at < DUE_PAUSE)
    return _result(air, State.IDLE if just_aired else State.DUE, minutes=minutes, end=end)


def _opened(
    config: RoomConfig, learned: Learned, session: Session, air: _Air, now: datetime
) -> Evaluation:
    """Keep airing, or say "close" once the target or the limit is reached."""
    house, climate = config.house, air.climate
    opening = _opening(learned, session, now)
    session.mild = _hold(
        session.mild,
        on=climate.outdoor_temperature >= house.open_threshold,
        off=climate.outdoor_temperature < house.open_threshold - MILD_BAND,
    )
    if session.mild or session.needed_at is None:
        # Mild outdoors, or a window opened in a room that needed no airing: it is just open.
        return _result(air, State.OPEN, opening=opening)
    # The target and the limit refer to the room as it was when the airing began – the wettest
    # air since: the air cools while airing and warms up again afterwards.
    start = session.aim or climate
    limit = limit_minutes(house, learned, start.temperature, climate.outdoor_temperature)
    glass = _glass(config, air.inputs, start.temperature, climate.outdoor_temperature)
    end = end_excess(config, learned, climate, start, glass)
    # Counted from when the airing had a point: a room that turns humid with its window already
    # open (a shower) gets its minutes from then, not a "close" at once.
    elapsed = (now - session.needed_at).total_seconds() / 60
    to_limit = limit - elapsed
    to_target = None
    if not climate.fresh:
        pass  # stale values never say "dry enough"
    elif not air.helps:
        to_target = 0.0  # the outdoor air is as wet as the room's: nothing to gain by airing on
    elif end is not None:
        rate = rate_at(
            cluster_rate(learned, opening, session.count),
            start.temperature - climate.outdoor_temperature,
        )
        to_target = log(climate.excess / end) / rate if climate.excess > end else 0.0
    reached = to_target == 0.0
    if session.done_at is not None or (elapsed >= _MIN_MINUTES and (reached or to_limit <= 0)):
        return _result(air, State.CLOSE, remaining=0, end=end, opening=opening)
    if reached:
        waiting_for = WaitingFor.MIN_TIME
        remaining = _MIN_MINUTES - elapsed
    elif to_target is not None and to_target < to_limit:
        waiting_for = WaitingFor.TARGET
        remaining = max(to_target, _MIN_MINUTES - elapsed)
    else:
        waiting_for = WaitingFor.LIMIT
        remaining = to_limit
    return _result(
        air,
        State.AIRING,
        remaining=ceil(remaining),
        waiting_for=waiting_for,
        end=end,
        opening=opening,
    )


def _note_need(session: Session, air: _Air, now: datetime) -> None:
    """Keep track of whether the open window is an airing, since when, and of which air."""
    if air.reason is not Reason.NONE:
        if session.needed_at is None:
            session.needed_at = now
            session.aim = air.climate
    elif (
        session.needed_at is not None
        and session.needed_at > session.opened_at
        and now - session.needed_at < MIN_AIRING
    ):
        # The window had been open for a while when the room seemed to need airing – and a
        # moment later it does not: one stray reading, not a shower. It is just open again.
        session.needed_at = session.aim = None
    if session.aim is not None and air.climate.excess > session.aim.excess + MAX_RISE:
        # Clearly wetter than it was (a shower, not a sensor's wobble): that is what has to go.
        session.aim = air.climate


def evaluate(
    config: RoomConfig, state: RoomState, inputs: Inputs, climate: Climate, now: datetime
) -> Evaluation:
    """Decide what the room recommends.

    Updates what `state` holds across thresholds (humid, at risk of condensation, mild weather)
    and since when the running session has a reason to be an airing.
    """
    air = _assess(config, state, inputs, climate)
    session = state.session
    if session is not None and session.stretch_at is not None:
        # Also for doors that do not show yet: their minutes count from the opening.
        _note_need(session, air, now)
    # A door that just opened still counts as closed.
    if session is None or session.stretch_at is None or not session.shows(now):
        return _closed(config, state, air, now)
    return _opened(config, state.learned, session, air, now)


def step(config: RoomConfig, state: RoomState, inputs: Inputs, now: datetime) -> Evaluation | None:
    """Take new inputs: follow the session, learn from a finished one, and evaluate the room.

    Returns None while the room or the outdoor side has no values. `state` is updated in place.
    """
    climate = measure(inputs, now)
    advance(state, inputs, climate, now)
    if climate is None:
        return None
    evaluation = evaluate(config, state, inputs, climate, now)
    session = state.session
    if evaluation.state is State.CLOSE and session is not None and session.done_at is None:
        session.done_at = now  # "close" stays until the window is closed
    return evaluation
