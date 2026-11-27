"""A room to drive the engine with in tests: air by excess or humidity, minute by minute."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import exp

from custom_components.ventilation_pro.engine.model import (
    Airing,
    Contact,
    Evaluation,
    Inputs,
    Opening,
    Pair,
    Reading,
    Rebound,
    RoomConfig,
    RoomState,
    Session,
)
from custom_components.ventilation_pro.engine.psychro import absolute_humidity
from custom_components.ventilation_pro.engine.room import step

T0 = datetime(2026, 1, 10, 8, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def humidity_for(excess: float, temperature: float, outdoor: float, outdoor_rh: float) -> float:
    """The relative humidity at which a room holds `excess` g/m³ more than the outdoor air."""
    wanted = absolute_humidity(outdoor, outdoor_rh) + excess
    return 100 * wanted / absolute_humidity(temperature, 100)


def air(
    minute: float,
    *,
    excess: float = 3.0,
    rh: float | None = None,
    temperature: float = 21.0,
    outdoor: float = 0.0,
    outdoor_rh: float = 80.0,
    window: bool = False,
    door: bool = False,
    position: Opening = Opening.UNKNOWN,
    stale: bool = False,
    room_temperature: float | None = None,
) -> Inputs:
    """Inputs of a room with one sensor pair, a window and a door, reported at `minute`."""
    reported = at(minute) - (timedelta(minutes=30) if stale else timedelta(0))
    humidity = humidity_for(excess, temperature, outdoor, outdoor_rh) if rh is None else rh
    return Inputs(
        pairs=(Pair(Reading(temperature, reported), Reading(humidity, reported)),),
        outdoor_temperature=Reading(outdoor, at(minute)),
        outdoor_humidity=Reading(outdoor_rh, at(minute)),
        contacts=(Contact(window), Contact(door, door=True)),
        room_temperature=None
        if room_temperature is None
        else Reading(room_temperature, at(minute)),
        position=position,
    )


class Room:
    """A room and its state, stepped by minute."""

    def __init__(self, config: RoomConfig | None = None, state: RoomState | None = None) -> None:
        self.config = config or RoomConfig()
        self.state = state or RoomState()

    # Methods, not attributes: what they return changes with every step.
    def last(self) -> Airing | None:
        return self.state.learned.last

    def session(self) -> Session | None:
        return self.state.session

    def watch(self) -> Rebound | None:
        return self.state.rebound

    def at(self, minute: float, **kwargs: object) -> Evaluation:
        result = step(self.config, self.state, air(minute, **kwargs), at(minute))  # type: ignore[arg-type]
        assert result is not None
        return result

    def airing(
        self,
        start: float,
        minutes: float,
        *,
        excess: float,
        rate: float,
        cooling: float = 0.0,
        every: float = 0.5,
        tail: float = 3.0,
        **kwargs: object,
    ) -> Evaluation:
        """Open the window at `start` for `minutes`; the excess decays by `rate` per minute.

        The room cools by `cooling` K per minute. Afterwards the window is closed and the air
        stays as it is for `tail` minutes, which ends the session.
        """
        temperature = float(kwargs.pop("temperature", 21.0))  # type: ignore[arg-type]
        self.at(start, excess=excess, temperature=temperature, **kwargs)
        elapsed = 0.0
        while elapsed <= minutes:
            self.at(
                start + elapsed,
                excess=excess * exp(-rate * elapsed),
                temperature=temperature - cooling * elapsed,
                window=True,
                **kwargs,
            )
            elapsed += every
        end = excess * exp(-rate * minutes)
        cooled = temperature - cooling * minutes
        result = self.at(start + minutes, excess=end, temperature=cooled, **kwargs)
        for step_ in range(1, int(tail / every) + 1):
            result = self.at(
                start + minutes + step_ * every, excess=end, temperature=cooled, **kwargs
            )
        return result
