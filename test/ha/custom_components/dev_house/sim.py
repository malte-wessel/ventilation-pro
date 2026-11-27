"""A crude model of moist air in rooms, and of battery sensors that report it late and unevenly.

Per room: air that exchanges with the outdoors through leaks and open windows, a reservoir (walls,
furniture) that takes up moisture and gives it back after an airing, a moisture source, and a
temperature that falls while a window is open and is heated back to the room's setpoint.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from math import ceil, exp, sqrt
import random
from typing import Any

from .house import OUTDOOR_HUMIDITY, OUTDOOR_TEMPERATURE, ROOMS, Probe, Room

LEAKS = 0.08  # air changes per hour with everything closed
# Deliberately not the ratios the integration assumes before it has learned: a house that
# agrees with the guesses would hide what happens when they are wrong.
TILT_FACTOR = 1 / 9  # a tilted window against an open one
CROSS_FACTOR = 1.5  # two windows open in a room: a draught, more than twice one window
COVER_FACTOR = 0.4  # an open window behind a closed shutter
COVER_CLOSED_BELOW = 20  # per cent open up to which a shutter still shields its window
AIR_TO_RESERVOIR = 0.9  # per hour: how fast the air and the reservoir even out, seen from the air
RESERVOIR_TO_AIR = 0.09  # the same seen from the reservoir, which holds ten times as much
HEATING = 2.0  # per hour: how fast the room returns to its setpoint
SENSOR_LAG = 75.0  # seconds a sensor needs to follow the air
# Seconds between two reports of a value; temperature and humidity run on their own clocks.
TEMPERATURE_EVERY = (90.0, 180.0)
HUMIDITY_EVERY = (45.0, 120.0)

CLOSED, TILTED, OPEN = "closed", "tilted", "open"


def saturation(temperature: float) -> float:
    """Return the g/m³ of water the air holds at 100 % and `temperature` °C."""
    pressure = 6.112 * exp(17.62 * temperature / (243.12 + temperature))
    return 216.7 * pressure / (273.15 + temperature)


@dataclass
class Channel:
    """One value a device reports; its entity writes a state only when the device reports."""

    value: Any = None
    available: bool = True
    listeners: list[Callable[[], None]] = field(default_factory=list)

    def publish(self, value: Any) -> None:
        """Report a value; sensors stay quiet while it has not changed."""
        if value != self.value:
            self.value = value
            self.notify()

    def notify(self) -> None:
        """Tell the entity to write its state."""
        for listener in list(self.listeners):
            listener()


@dataclass
class ProbeState:
    """A sensor's lagging view of the air and its two report clocks."""

    probe: Probe
    temperature: float
    humidity: float  # absolute, g/m³
    next_temperature: float = 0.0
    next_humidity: float = 0.0
    temperature_channel: Channel = field(default_factory=Channel)
    humidity_channel: Channel = field(default_factory=Channel)


@dataclass
class RoomState:
    """A room's air, its reservoir, its windows and its sensors."""

    room: Room
    temperature: float
    humidity: float  # absolute, g/m³
    reservoir: float
    windows: dict[str, str]
    contacts: dict[str, Channel]
    handles: dict[str, Channel]
    covers: dict[str, Channel]  # per window with a shutter: how far it is open, 0 to 100
    probes: dict[str, ProbeState]


@dataclass
class Simulation:
    """The whole house."""

    outdoor_temperature: float = OUTDOOR_TEMPERATURE
    outdoor_humidity: float = OUTDOOR_HUMIDITY
    clock: float = 0.0  # simulated seconds
    rooms: dict[str, RoomState] = field(default_factory=dict)
    outdoor_temperature_channel: Channel = field(default_factory=Channel)
    outdoor_humidity_channel: Channel = field(default_factory=Channel)
    rng: random.Random = field(default_factory=lambda: random.Random(7))

    def __post_init__(self) -> None:
        """Start every room at its setpoint and its starting humidity."""
        for room in ROOMS:
            humidity = saturation(room.setpoint) * room.start_humidity / 100
            state = RoomState(
                room=room,
                temperature=room.setpoint,
                humidity=humidity,
                reservoir=humidity,
                windows={window.object_id: CLOSED for window in room.windows},
                contacts={window.object_id: Channel(value=False) for window in room.windows},
                handles={w.object_id: Channel(value=CLOSED) for w in room.windows if w.handle},
                covers={w.object_id: Channel(value=100) for w in room.windows if w.cover},
                probes={},
            )
            for probe in room.probes:
                state.probes[probe.object_id] = ProbeState(
                    probe, room.setpoint + probe.offset, humidity
                )
            self.rooms[room.name] = state
        self.outdoor_temperature_channel.value = self.outdoor_temperature
        self.outdoor_humidity_channel.value = self.outdoor_humidity
        self._report(force=True)

    @property
    def outdoor_absolute(self) -> float:
        """The outdoor air's water in g/m³."""
        return saturation(self.outdoor_temperature) * self.outdoor_humidity / 100

    def room_of_window(self, object_id: str) -> RoomState:
        """The room a window belongs to."""
        return next(room for room in self.rooms.values() if object_id in room.windows)

    def set_window(self, object_id: str, position: str) -> None:
        """Move a window; its contact (and handle) report at once."""
        room = self.room_of_window(object_id)
        room.windows[object_id] = position
        room.contacts[object_id].publish(position != CLOSED)
        if object_id in room.handles:
            room.handles[object_id].publish(position)

    def set_cover(self, object_id: str, position: int) -> None:
        """Move the shutter in front of a window: 0 is closed, 100 open."""
        self.room_of_window(object_id).covers[object_id].publish(position)

    def set_outdoor(self, temperature: float | None, humidity: float | None) -> None:
        """Change the weather."""
        if temperature is not None:
            self.outdoor_temperature = temperature
            self.outdoor_temperature_channel.publish(round(temperature, 1))
        if humidity is not None:
            self.outdoor_humidity = humidity
            self.outdoor_humidity_channel.publish(round(humidity))

    def exchange(self, room: RoomState) -> float:
        """Air changes per hour through the room's open windows (stack effect: √ΔT)."""
        openings = 0.0
        wide = 0  # windows wide open with nothing in front
        for object_id, position in room.windows.items():
            share = {OPEN: 1.0, TILTED: TILT_FACTOR}.get(position, 0.0)
            cover = room.covers.get(object_id)
            if cover is not None and cover.value <= COVER_CLOSED_BELOW:
                share *= COVER_FACTOR
            elif position == OPEN:
                wide += 1
            openings += share
        if wide >= 2:
            openings *= CROSS_FACTOR
        delta = max(room.temperature - self.outdoor_temperature, 5.0)
        return room.room.rate * openings * sqrt(delta / 20)

    def step(self, seconds: float) -> None:
        """Advance the air by `seconds` of simulated time, then let the sensors report."""
        for room in self.rooms.values():
            through_windows = self.exchange(room)
            # Small steps keep the explicit integration stable at high speed and open windows.
            parts = ceil(seconds / 3600 * (through_windows + LEAKS + AIR_TO_RESERVOIR) / 0.05)
            hours = seconds / 3600 / max(parts, 1)
            for _ in range(max(parts, 1)):
                to_reservoir = room.humidity - room.reservoir
                room.humidity += hours * (
                    room.room.source
                    - (through_windows + LEAKS) * (room.humidity - self.outdoor_absolute)
                    - AIR_TO_RESERVOIR * to_reservoir
                )
                room.reservoir += hours * RESERVOIR_TO_AIR * to_reservoir
                room.temperature += hours * (
                    HEATING * (room.room.setpoint - room.temperature)
                    - room.room.cooling
                    * through_windows
                    * (room.temperature - self.outdoor_temperature)
                )
            room.humidity = min(room.humidity, saturation(room.temperature))
            follow = min(1.0, seconds / SENSOR_LAG)
            for probe in room.probes.values():
                actual = room.temperature + probe.probe.offset
                probe.temperature += (actual - probe.temperature) * follow
                probe.humidity += (room.humidity - probe.humidity) * follow
        self.clock += seconds
        self._report(force=False)

    def _report(self, *, force: bool) -> None:
        for room in self.rooms.values():
            for probe in room.probes.values():
                if force or self.clock >= probe.next_temperature:
                    probe.next_temperature = self.clock + self.rng.uniform(*TEMPERATURE_EVERY)
                    probe.temperature_channel.publish(round(probe.temperature, 1))
                if force or self.clock >= probe.next_humidity:
                    probe.next_humidity = self.clock + self.rng.uniform(*HUMIDITY_EVERY)
                    relative = 100 * probe.humidity / saturation(probe.temperature)
                    probe.humidity_channel.publish(round(min(relative, 100.0), 1))
