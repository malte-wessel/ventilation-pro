"""A room at one moment: its air, whether it needs airing, and when the window can close."""

from __future__ import annotations

from datetime import datetime
from math import ceil, floor, log
from typing import NamedTuple

from .learn import classify, cluster_rate, rate_at, reference_rate
from .model import (
    CONDENSATION_HIGH,
    DUE_PAUSE,
    MAX_AGE,
    MIN_AIRING,
    MIN_DELTA,
    MIN_START,
    MIN_TARGET,
    PAIR_SKEW,
    RH_HIGH,
    SEED_REBOUND,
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
from .psychro import absolute_humidity, dew_point, glass_temperature, humidity_at_dew_point
from .session import advance

_MIN_MINUTES = MIN_AIRING.total_seconds() / 60


def _is_fresh(temperature: Reading, humidity: Reading, now: datetime) -> bool:
    return (
        abs(temperature.at - humidity.at) <= PAIR_SKEW
        and now - min(temperature.at, humidity.at) <= MAX_AGE
    )


def measure(inputs: Inputs, now: datetime) -> Climate | None:
    """Return the room's air against the outdoor air; None while a side has no values.

    Fresh pairs win. Without one the latest values still describe a quiet room – sensors that
    report only changes stay silent there – but they are marked, and nothing is learned from them.
    """
    outdoor_temperature, outdoor_humidity = inputs.outdoor_temperature, inputs.outdoor_humidity
    complete = [
        (pair.temperature, pair.humidity)
        for pair in inputs.pairs
        if pair.temperature is not None
        and pair.humidity is not None
        and 0 < pair.humidity.value <= 100
    ]
    if outdoor_temperature is None or outdoor_humidity is None or not complete:
        return None
    fresh = [pair for pair in complete if _is_fresh(*pair, now)]
    used = fresh or complete
    # The wettest spot decides, as a hygrometer in the worst corner would.
    wettest = max(used, key=lambda pair: absolute_humidity(pair[0].value, pair[1].value))
    temperature = (
        inputs.room_temperature.value
        if inputs.room_temperature is not None
        else sum(pair[0].value for pair in used) / len(used)
    )
    return Climate(
        at=max(max(pair[0].at, pair[1].at) for pair in used),
        temperature=temperature,
        humidity=max(pair[1].value for pair in used),
        absolute_humidity=absolute_humidity(wettest[0].value, wettest[1].value),
        dew_point=dew_point(wettest[0].value, wettest[1].value),
        outdoor_temperature=outdoor_temperature.value,
        outdoor_absolute_humidity=absolute_humidity(
            outdoor_temperature.value, outdoor_humidity.value
        ),
        fresh=bool(fresh),
    )


def limit_minutes(
    house: HouseConfig, learned: Learned, room_temperature: float, outdoor: float
) -> int | None:
    """Return the longest airing in minutes; None when it is mild enough to leave windows open.

    The table by outdoor temperature, shortened – never lengthened – by how fast the room cools.
    """
    if outdoor >= house.open_threshold:
        return None
    limit = next(
        (minutes for below, minutes in house.limits if outdoor < below), house.limits[-1][1]
    )
    if learned.drop:
        comfort = house.max_drop / (learned.drop * max(room_temperature - outdoor, MIN_DELTA))
        limit = min(limit, floor(comfort))
    return max(limit, floor(_MIN_MINUTES))


def end_excess(
    config: RoomConfig,
    learned: Learned,
    climate: Climate,
    *,
    room_temperature: float,
    start_excess: float,
) -> float | None:
    """Return the excess at which an airing has done its job; None if airing cannot get there.

    The room is aired enough at the target humidity, and with the dew point a margin below the
    pane. Part of the removed moisture comes back from walls and furniture, so the airing has to
    go below the target by that share.
    """
    house = config.house
    glass = glass_temperature(climate.outdoor_temperature, room_temperature, config.glass_factor)
    target = (
        min(
            absolute_humidity(room_temperature, house.rh_target),
            humidity_at_dew_point(glass - house.dew_margin, room_temperature),
        )
        - climate.outdoor_absolute_humidity
    )
    if target < MIN_TARGET:
        return None
    share = SEED_REBOUND if learned.rebound is None else learned.rebound
    end = (target - share * start_excess) / (1 - share)
    return end if end > MIN_TARGET else None


def _opening(learned: Learned, session: Session, now: datetime) -> Opening:
    """Tell how far the windows are open: from the contact, else from how fast the air dries."""
    if session.position is not Opening.UNKNOWN:
        return session.position
    start = session.start
    latest = next((sample for sample in reversed(session.samples) if sample.fresh), None)
    if (
        start is None
        or latest is None
        or not start.fresh
        or start.excess < MIN_START
        or now - session.opened_at < MIN_AIRING
    ):
        return Opening.UNKNOWN
    if latest.excess >= start.excess:
        return Opening.TILTED  # no drier after minutes: hardly any exchange
    minutes = (latest.at - session.opened_at).total_seconds() / 60
    observed = log(start.excess / max(latest.excess, MIN_TARGET)) / minutes
    return classify(learned, reference_rate(observed, start.temperature - start.outdoor))


class _Air(NamedTuple):
    """How the room's air is, whatever the windows do."""

    climate: Climate
    reason: Reason
    severity: Severity
    condensation: int
    glass: float


def _assess(config: RoomConfig, climate: Climate) -> _Air:
    glass = glass_temperature(climate.outdoor_temperature, climate.temperature, config.glass_factor)
    above_glass = climate.dew_point - glass
    condensation = 3 if above_glass >= CONDENSATION_HIGH else 2 if above_glass >= 0 else 0
    humid = climate.humidity >= config.house.rh_trigger
    if condensation == 3 or climate.humidity >= RH_HIGH:
        severity = Severity.HIGH
    elif condensation or humid:
        severity = Severity.ELEVATED
    else:
        severity = Severity.OK
    # Airing helps only while the room's air holds clearly more water than the outdoor air.
    if climate.excess <= config.house.delta_min or not (humid or condensation):
        reason = Reason.NONE
    else:
        reason = Reason.CONDENSATION if condensation else Reason.HUMIDITY
    return _Air(climate, reason, severity, condensation, glass)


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
    house, learned, climate = config.house, state.learned, air.climate
    delta = climate.temperature - climate.outdoor_temperature
    limit = limit_minutes(house, learned, climate.temperature, climate.outdoor_temperature)
    longest = house.limits[-1][1] if limit is None else limit
    end = end_excess(
        config,
        learned,
        climate,
        room_temperature=climate.temperature,
        start_excess=climate.excess,
    )
    minutes = longest
    if end is not None:
        rate = rate_at(cluster_rate(learned, Opening.OPEN), delta)
        needed = ceil(log(max(climate.excess / end, 1.0)) / rate)
        minutes = min(max(needed, floor(_MIN_MINUTES)), longest)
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
    climate = air.climate
    opening = _opening(learned, session, now)
    # The target and the limit refer to the room as it was when the window opened: the air cools
    # while airing and warms up again afterwards.
    start = session.start
    room_temperature = start.temperature if start else climate.temperature
    limit = limit_minutes(config.house, learned, room_temperature, climate.outdoor_temperature)
    if limit is None:
        return _result(air, State.OPEN, opening=opening)
    end = end_excess(
        config,
        learned,
        climate,
        room_temperature=room_temperature,
        start_excess=start.excess if start else climate.excess,
    )
    elapsed = (now - session.opened_at).total_seconds() / 60
    to_limit = limit - elapsed
    to_target = None
    if end is not None and climate.fresh:  # stale values never say "dry enough"
        rate = rate_at(
            cluster_rate(learned, opening), room_temperature - climate.outdoor_temperature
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


def evaluate(config: RoomConfig, state: RoomState, climate: Climate, now: datetime) -> Evaluation:
    """Decide what the room recommends."""
    air = _assess(config, climate)
    session = state.session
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
    evaluation = evaluate(config, state, climate, now)
    session = state.session
    if evaluation.state is State.CLOSE and session is not None and session.done_at is None:
        session.done_at = now  # "close" stays until the window is closed
    return evaluation
