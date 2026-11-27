"""The engine's data: settings, inputs, what a room has learned and what it concludes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from math import inf

# An airing is never recommended shorter than this, and "close" never comes earlier.
MIN_AIRING = timedelta(minutes=3)
# Openings shorter than this are someone looking out or a contact bouncing, not an airing.
PASS_THROUGH = timedelta(seconds=60)
# A door has to stay open this long before the room treats it as an airing.
DOOR_DELAY = timedelta(minutes=5)
# A session ends this long after the last contact closed: a reopen before continues it, and the
# sensors need about that long to report the air as it was when the window closed.
END_DELAY = timedelta(minutes=2)
# After an airing the room does not ask for the next one this long: moisture comes back from walls
# and furniture first, and the room should warm up again.
DUE_PAUSE = timedelta(minutes=30)
# An airing longer than this teaches nothing: by then the air has settled, or the window was
# simply left open. Its samples are not kept either.
MAX_EVIDENCE = timedelta(minutes=60)
# The rebound is read from the first fresh sample in this window after closing.
REBOUND_AFTER = timedelta(minutes=30)
REBOUND_UNTIL = timedelta(minutes=45)
# A temperature and humidity pair is fresh when one of the two reported within MAX_AGE. Sensors
# report a value only when it changes – and so does the recorder – so the older of the two is
# still what the sensor reads, as long as the other shows it is alive.
MAX_AGE = timedelta(minutes=10)

# g/m³ a target has to stay above the outdoor air to count as reachable by airing.
MIN_TARGET = 0.5
# Relative humidity from which a room is "high" whatever the trigger is set to.
RH_HIGH = 70.0
# Kelvin the dew point lies above the pane for the higher condensation stage.
CONDENSATION_HIGH = 2.0

# Air exchange per minute at 20 K between room and outdoors, until a room has learned its own.
SEED_RATE = 0.01
# How much slower a tilted window exchanges air than an open one, until both are learned.
TILT_RATIO = 6.0
# Share of the removed moisture that comes back after closing, until a room has learned its own.
SEED_REBOUND = 0.3
# The largest share a room can learn; above it an airing would never be enough.
MAX_REBOUND = 0.8
# The temperature difference rates are normalised to, and the smallest one that still counts.
REFERENCE_DELTA = 20.0
MIN_DELTA = 5.0
# g/m³ above the outdoor air from which a decay tells something about the opening.
MIN_START = 1.5


class State(StrEnum):
    """What a room recommends."""

    IDLE = "idle"
    DUE = "due"
    AIRING = "airing"
    CLOSE = "close"
    OPEN = "open"


class Reason(StrEnum):
    """Why a room needs airing."""

    HUMIDITY = "humidity"
    CONDENSATION = "condensation"
    NONE = "none"


class Severity(StrEnum):
    """How bad the room's air is, for colours."""

    OK = "ok"
    ELEVATED = "elevated"
    HIGH = "high"


class WaitingFor(StrEnum):
    """What ends the running airing."""

    TARGET = "target"
    LIMIT = "limit"
    MIN_TIME = "min_time"


class Opening(StrEnum):
    """How far the windows are open, as far as known."""

    OPEN = "open"
    TILTED = "tilted"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class HouseConfig:
    """Settings for all rooms."""

    rh_trigger: float = 60.0
    rh_target: float = 55.0
    delta_min: float = 1.5
    dew_margin: float = 1.0
    open_threshold: float = 15.0
    # Longest airing in minutes while it is colder outside than the first value; rows ascending.
    limits: tuple[tuple[float, int], ...] = ((0.0, 6), (5.0, 8), (10.0, 12), (inf, 20))
    max_drop: float = 1.5


@dataclass(frozen=True)
class RoomConfig:
    """Settings of one room, with those of its house."""

    house: HouseConfig = field(default_factory=HouseConfig)
    glass_factor: float = 0.7


@dataclass(frozen=True)
class Reading:
    """A sensor value and when it was reported."""

    value: float
    at: datetime


@dataclass(frozen=True)
class Pair:
    """Temperature and relative humidity measured at the same spot."""

    temperature: Reading | None
    humidity: Reading | None


@dataclass(frozen=True)
class Contact:
    """A window or door contact."""

    open: bool
    door: bool = False


@dataclass(frozen=True)
class Inputs:
    """Everything a room reads at one moment."""

    pairs: tuple[Pair, ...]
    outdoor_temperature: Reading | None
    outdoor_humidity: Reading | None
    contacts: tuple[Contact, ...] = ()
    room_temperature: Reading | None = None
    # What a contact that tells tilted from open says; UNKNOWN without one or while it is closed.
    position: Opening = Opening.UNKNOWN


@dataclass(frozen=True)
class Climate:
    """The room's air against the outdoor air at one moment."""

    at: datetime  # the newest report it is based on
    temperature: float
    humidity: float
    absolute_humidity: float
    dew_point: float
    outdoor_temperature: float
    outdoor_absolute_humidity: float
    fresh: bool

    @property
    def excess(self) -> float:
        """The g/m³ of water the room's air holds more than the outdoor air."""
        return self.absolute_humidity - self.outdoor_absolute_humidity


@dataclass(frozen=True)
class Sample:
    """One measurement of a session."""

    at: datetime
    excess: float
    temperature: float
    outdoor: float
    fresh: bool


@dataclass
class Session:
    """From the first contact opening until END_DELAY after the last one closed."""

    opened_at: datetime
    start: Sample | None  # the air when the first contact opened
    door_only: bool  # so far only doors were open
    stretch_at: datetime | None  # since when a contact is open; None while all are closed
    open_time: timedelta = timedelta(0)  # open before the current stretch
    closed_at: datetime | None = None
    samples: list[Sample] = field(default_factory=list)
    position: Opening = Opening.UNKNOWN
    mixed: bool = False  # the position changed between tilted and open
    done_at: datetime | None = None  # when the room first said "close"; it stays with that

    def open_for(self, now: datetime) -> timedelta:
        """How long contacts were open in total, flaps left out."""
        running = now - self.stretch_at if self.stretch_at else timedelta(0)
        return self.open_time + running

    def shows(self, now: datetime) -> bool:
        """Whether the room shows it as an airing: windows at once, doors after DOOR_DELAY."""
        return not self.door_only or self.open_for(now) >= DOOR_DELAY

    def counts(self, now: datetime) -> bool:
        """Whether it was an airing at all, not a pass-through."""
        return self.open_for(now) >= (DOOR_DELAY if self.door_only else PASS_THROUGH)


@dataclass
class Cluster:
    """A learned air exchange rate per minute at REFERENCE_DELTA, and how many sessions made it."""

    rate: float
    sessions: int = 0


@dataclass(frozen=True)
class Airing:
    """The last finished airing."""

    closed_at: datetime
    minutes: float
    start_excess: float | None
    end_excess: float | None
    rate: float | None  # per minute at REFERENCE_DELTA; None if it taught nothing
    opening: Opening


@dataclass
class Learned:
    """What a room has learned from its airings."""

    open: Cluster = field(default_factory=lambda: Cluster(SEED_RATE))
    tilted: Cluster = field(default_factory=lambda: Cluster(SEED_RATE / TILT_RATIO))
    rebound: float | None = None
    # Kelvin the room cools per minute and per kelvin between room and outdoors.
    drop: float | None = None
    days: int = 0
    last_day: str | None = None
    last: Airing | None = None


@dataclass(frozen=True)
class Rebound:
    """A finished airing whose moisture return is still to be measured."""

    closed_at: datetime
    start_excess: float
    end_excess: float


@dataclass
class RoomState:
    """What a room carries from one evaluation to the next; all of it is stored."""

    learned: Learned = field(default_factory=Learned)
    session: Session | None = None
    rebound: Rebound | None = None
    closed_at: datetime | None = None  # when the last airing that counted ended


@dataclass(frozen=True)
class Evaluation:
    """What a room concludes at one moment."""

    state: State
    reason: Reason
    severity: Severity
    minutes: int | None  # recommended airing while the windows are closed and airing would help
    remaining_minutes: int | None  # while airing; 0 once it says "close"
    waiting_for: WaitingFor | None
    target: float | None  # g/m³ the airing aims for, while one is due or running
    opening: Opening
    condensation: int  # 0, 2 (dew point at the pane) or 3 (CONDENSATION_HIGH above it)
    glass_temperature: float
    climate: Climate
