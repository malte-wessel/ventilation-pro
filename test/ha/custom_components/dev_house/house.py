"""The simulated house: rooms, their sensors, windows and doors (all fictional)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Probe:
    """A battery sensor with temperature and humidity; `object_id` prefixes its entity ids."""

    object_id: str
    name: str
    # How far above the room's air it reads (a radiator thermostat sits at the radiator).
    offset: float = 0.4


@dataclass(frozen=True)
class Window:
    """A window or door with a contact.

    `handle` adds a sensor that tells tilted from open; `cover` a shutter in front of it, as
    the entity `cover.<object_id>_shutter`.
    """

    object_id: str
    name: str
    door: bool = False
    handle: bool = False
    cover: bool = False


@dataclass(frozen=True)
class Room:
    """A room and how its air behaves."""

    name: str
    icon: str
    probes: tuple[Probe, ...]
    windows: tuple[Window, ...]
    setpoint: float = 21.0
    # Air changes per hour of one window wide open at 20 K between room and outdoors.
    rate: float = 1.5
    # g/m³ per hour that people, plants and laundry add to the air.
    source: float = 0.4
    # Relative humidity the room starts with: some rooms are due for airing right away.
    start_humidity: float = 55.0
    # Share of the air exchange that shows as falling temperature at the sensors: small where
    # they sit away from the window, large where one hangs right under it.
    cooling: float = 0.25


ROOMS: tuple[Room, ...] = (
    Room(
        "Living room",
        "mdi:sofa",
        (Probe("living_room_thermostat", "Thermostat Living room"),),
        (Window("terrace_door", "Terrace door", door=True, cover=True),),
        setpoint=21.5,
        rate=2.4,
        source=0.4,
        start_humidity=54.0,
    ),
    Room(
        "Kitchen",
        "mdi:stove",
        (Probe("kitchen_thermostat", "Thermostat Kitchen"),),
        (Window("kitchen_window", "Kitchen window"),),
        rate=1.5,
        source=0.5,
        start_humidity=58.0,
    ),
    Room(
        "Hallway",
        "mdi:door",
        (Probe("hallway_thermostat", "Thermostat Hallway"),),
        (Window("front_door", "Front door", door=True),),
        setpoint=19.0,
        rate=2.4,
        source=0.2,
        start_humidity=50.0,
    ),
    Room(
        "Bedroom",
        "mdi:bed",
        (Probe("bedroom_thermostat", "Thermostat Bedroom"),),
        (
            Window("bedroom_window_left", "Bedroom window left", cover=True),
            Window("bedroom_window_right", "Bedroom window right", cover=True),
        ),
        setpoint=19.0,
        rate=1.0,
        source=0.5,
        start_humidity=63.0,
    ),
    Room(
        "Nursery",
        "mdi:human-child",
        (Probe("nursery_thermostat", "Thermostat Nursery"),),
        (Window("nursery_window", "Nursery window", cover=True),),
        setpoint=20.0,
        rate=1.5,
        source=0.6,
        start_humidity=66.0,
    ),
    Room(
        "Bathroom",
        "mdi:shower",
        (
            Probe("bathroom_thermostat", "Thermostat Bathroom"),
            # A hygrometer next to the tub, away from the radiator.
            Probe("bathroom_hygrometer", "Hygrometer Bathroom", offset=0.0),
        ),
        (Window("bathroom_window", "Bathroom window", handle=True),),
        setpoint=22.0,
        rate=1.5,
        source=0.5,
        start_humidity=61.0,
    ),
    Room(
        "Attic office",
        "mdi:home-roof",
        (
            Probe("attic_office_thermostat_front", "Thermostat Attic office front"),
            Probe("attic_office_thermostat_back", "Thermostat Attic office back"),
        ),
        (
            Window("attic_office_window_front", "Attic office window front"),
            Window("attic_office_window_back", "Attic office window back"),
        ),
        setpoint=22.0,
        rate=2.6,  # roof windows: a strong draught …
        source=0.4,
        start_humidity=61.0,
        cooling=0.6,  # … and thermostats right under them
    ),
)

OUTDOOR_TEMPERATURE = 2.0
OUTDOOR_HUMIDITY = 85.0
FRONT_DOOR = "front_door"
