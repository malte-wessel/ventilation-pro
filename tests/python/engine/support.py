"""A room to drive the engine with in tests: air by excess or humidity, minute by minute."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import exp

from custom_components.ventilation_pro.engine.model import (
    Airing,
    Cluster,
    Contact,
    Evaluation,
    Inputs,
    Learned,
    Opening,
    Pair,
    Rates,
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


def learned(
    *,
    open: Cluster | None = None,  # noqa: A002 – the name of the rate
    tilted: Cluster | None = None,
    covered: Cluster | None = None,
    windows: int = 1,
    **more: object,
) -> Learned:
    """What a room learned with `windows` open: its rates by how they were open."""
    rates = Rates(open or Cluster(), tilted or Cluster(), covered or Cluster())
    return Learned(rates={windows: rates}, **more)  # type: ignore[arg-type]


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
    second: bool | None = None,
    covered: bool = False,
    shuttered: bool = False,
    position: Opening = Opening.UNKNOWN,
    stale: bool = False,
    room_temperature: float | None = None,
) -> Inputs:
    """Inputs of a room with one sensor pair, a window and a door, reported at `minute`.

    `second` adds a second window (open or not); `covered` puts a closed cover in front of the
    first window; `shuttered` says every cover of the room is closed.
    """
    reported = at(minute) - (timedelta(minutes=30) if stale else timedelta(0))
    humidity = humidity_for(excess, temperature, outdoor, outdoor_rh) if rh is None else rh
    contacts = [Contact(window, covered=covered), Contact(door, door=True)]
    if second is not None:
        contacts.append(Contact(second))
    return Inputs(
        pairs=(Pair(Reading(temperature, reported), Reading(humidity, reported)),),
        outdoor_temperature=Reading(outdoor, at(minute)),
        outdoor_humidity=Reading(outdoor_rh, at(minute)),
        contacts=tuple(contacts),
        room_temperature=None
        if room_temperature is None
        else Reading(room_temperature, at(minute)),
        position=position,
        covered=shuttered,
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

    def rates(self, windows: int = 1) -> Rates:
        """What the room learned with that many windows open (nothing: empty rates)."""
        return self.state.learned.rates.get(windows, Rates())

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

        The room cools by `cooling` K per minute. Afterwards everything is closed and the air
        stays as it is for `tail` minutes, which ends the session. `second=True` opens the
        second window too.
        """
        temperature = float(kwargs.pop("temperature", 21.0))  # type: ignore[arg-type]
        closed = dict(kwargs)
        if kwargs.get("second") is not None:
            closed["second"] = False
        for key in ("covered", "position"):
            closed.pop(key, None)
        self.at(start, excess=excess, temperature=temperature, **closed)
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
        result = self.at(start + minutes, excess=end, temperature=cooled, **closed)
        for step_ in range(1, int(tail / every) + 1):
            result = self.at(
                start + minutes + step_ * every, excess=end, temperature=cooled, **closed
            )
        return result
