"""Sources of a room by key, and learning from a recorded history of them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from .model import (
    Contact,
    Inputs,
    Learned,
    Opening,
    Pair,
    Reading,
    RoomConfig,
    RoomState,
)
from .room import step


@dataclass(frozen=True)
class Layout:
    """Which sources feed a room, by key (entity ids on the Home Assistant side)."""

    pairs: tuple[tuple[str, str], ...]  # temperature, humidity
    outdoor_temperature: str
    outdoor_humidity: str
    contacts: tuple[tuple[str, bool], ...] = ()  # key, whether it is a door
    room_temperature: str | None = None
    position: str | None = None  # a contact that tells tilted from open

    @property
    def numbers(self) -> tuple[str, ...]:
        """The keys of everything that reports a number."""
        keys = [key for pair in self.pairs for key in pair]
        keys += [self.outdoor_temperature, self.outdoor_humidity]
        if self.room_temperature:
            keys.append(self.room_temperature)
        return tuple(dict.fromkeys(keys))

    @property
    def openings(self) -> tuple[str, ...]:
        """The keys of everything that opens."""
        keys = [key for key, _ in self.contacts]
        if self.position:
            keys.append(self.position)
        return tuple(dict.fromkeys(keys))


def collect(
    layout: Layout, numbers: Mapping[str, Reading], openings: Mapping[str, Opening]
) -> Inputs:
    """Build a room's inputs from the latest values by key.

    `openings` holds what is open right now: Opening.UNKNOWN for a plain contact, tilted or open
    for one that tells them apart.
    """
    contacts = [Contact(key in openings, door) for key, door in layout.contacts]
    position = openings.get(layout.position) if layout.position else None
    if layout.position:
        contacts.append(Contact(position is not None))
    return Inputs(
        pairs=tuple(
            Pair(numbers.get(temperature), numbers.get(humidity))
            for temperature, humidity in layout.pairs
        ),
        outdoor_temperature=numbers.get(layout.outdoor_temperature),
        outdoor_humidity=numbers.get(layout.outdoor_humidity),
        contacts=tuple(contacts),
        room_temperature=numbers.get(layout.room_temperature) if layout.room_temperature else None,
        position=position or Opening.UNKNOWN,
    )


@dataclass(frozen=True)
class Event:
    """A recorded change of one source.

    `value` is a number for sensors; for contacts an Opening while open (UNKNOWN for a plain
    contact) and None when closed. None also drops a sensor's value (it became unavailable).
    """

    at: datetime
    key: str
    value: float | Opening | None


def replay(config: RoomConfig, layout: Layout, events: Iterable[Event], until: datetime) -> Learned:
    """Run recorded events through the same sessions and learning as live; return what it learns."""
    state = RoomState()
    numbers: dict[str, Reading] = {}
    openings: dict[str, Opening] = {}
    for event in sorted(events, key=lambda event: event.at):
        if isinstance(event.value, Opening):
            openings[event.key] = event.value
        elif event.value is None:
            openings.pop(event.key, None)
            numbers.pop(event.key, None)
        else:
            numbers[event.key] = Reading(event.value, event.at)
        step(config, state, collect(layout, numbers, openings), event.at)
    # A session that closed at the end of the history still has to finish.
    step(config, state, collect(layout, numbers, openings), until)
    return state.learned
