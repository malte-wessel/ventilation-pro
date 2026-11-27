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
# The room's air is fresh when the sensor pair that decides reported within this time. Sensors
# report a value only when it changes – and so does the recorder – so one report of the pair is
# enough: the other value has simply not changed.
MAX_AGE = timedelta(minutes=10)
# A sample says how far the windows are open only this long after they opened: sensors lag.
OPENING_AFTER = timedelta(minutes=2)

# What sensors can plausibly report; anything else is an error value, not a measurement.
TEMPERATURE_RANGE = (-50.0, 70.0)
# Humidity sensors overshoot a little at saturation; up to here a value counts as 100 %.
MAX_HUMIDITY = 110.0

# g/m³ a target has to stay above the outdoor air to count as reachable by airing.
MIN_TARGET = 0.5
# Relative humidity from which a room is "high" whatever the trigger is set to.
RH_HIGH = 70.0
# Kelvin the dew point lies above the pane for the higher condensation stage.
CONDENSATION_HIGH = 2.0
# How far a value has to fall back below its threshold before a room stops being humid, at risk
# of condensation, or worth airing. Without these a value resting on a threshold flips the state
# with every report.
RH_BAND = 2.0
DEW_BAND = 0.5
EXCESS_BAND = 0.2
# The same for "mild enough to leave the window open", in kelvin.
MILD_BAND = 1.0
# A learned cooling rate may shorten the longest airing to this share of the table's value, not
# further: the air at a sensor cools fastest in the first minutes, so the shorter the airings
# get, the faster the room seems to cool – without a floor the limit would shrink by itself.
MIN_LIMIT_SHARE = 0.5

# Air exchange per minute of one open window at 20 K between room and outdoors, until a room has
# learned its own.
SEED_RATE = 0.01
# How much slower a tilted window exchanges air than an open one, until both are learned.
TILT_RATIO = 6.0
# The same for an open window behind a closed cover.
COVER_RATIO = 4.0
# Share of the removed moisture that comes back after closing, until a room has learned its own.
SEED_REBOUND = 0.3
# The largest share a room can learn: people in the room add moisture in the same half hour, and
# above this an airing could hardly ever be enough.
MAX_REBOUND = 0.6
# The temperature difference rates are normalised to, and the smallest one at which a rate can be
# learned: closer to outdoors the stack effect no longer drives the exchange.
REFERENCE_DELTA = 20.0
MIN_DELTA = 5.0
# g/m³ above the outdoor air from which a decay tells something about the opening.
MIN_START = 1.5
# An airing teaches the rate of a number of open windows if that many were open for at least
# this share of it; closing two windows one after the other does not spoil it.
STEADY_SHARE = 0.9
# A room that knows one way of opening takes an airing this many times faster (or slower) for the
# other way – once it has seen a second one like it. A single one may be a draught or a gust.
SWAP_FACTOR = 4.0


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
    """How the windows are open, as far as known."""

    OPEN = "open"
    TILTED = "tilted"
    COVERED = "covered"  # open, but every open window sits behind a closed cover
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
    # The factor while every cover of the room is closed: a cover keeps the pane warmer.
    glass_factor_covered: float | None = None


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
    covered: bool = False  # a closed cover sits in front of it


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
    # Every cover of the room is closed (and it has some): the panes are warmer.
    covered: bool = False

    @property
    def windows(self) -> int:
        """How many openings an airing with everything wide open uses: the windows, else doors."""
        return sum(not contact.door for contact in self.contacts) or len(self.contacts) or 1


@dataclass(frozen=True)
class Climate:
    """The room's air against the outdoor air at one moment."""

    at: datetime  # the newest report of the sensor pair that decides
    temperature: float  # of the room: its temperature source, else the mean of its sensors
    humidity: float  # the highest relative humidity of its sensors
    absolute_humidity: float  # at the wettest spot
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
    fresh: bool


@dataclass
class Session:
    """From the first contact opening until END_DELAY after the last one closed."""

    opened_at: datetime
    start: Climate | None  # the air when the first contact opened
    door_only: bool  # so far only doors were open
    stretch_at: datetime | None  # since when a contact is open; None while all are closed
    open_time: timedelta = timedelta(0)  # open before the current stretch
    closed_at: datetime | None = None
    samples: list[Sample] = field(default_factory=list)
    position: Opening = Opening.UNKNOWN  # what a contact that knows tilted from open says
    mixed: bool = False  # that position changed between tilted and open
    # Since when the room has a reason to be aired during this session: when the window opened
    # if it was due then, later if it became humid with the window open, None if it never has.
    # Without one an open window is just open – no countdown, no "close".
    needed_at: datetime | None = None
    # The wettest air since then, moved on when the room gets clearly wetter: what the airing
    # has to bring down.
    peak: Sample | None = None
    # Whether it is settled that this is an airing. At once for a room that was due when its
    # window opened; for one that seemed to turn humid later, once the next report agrees – a
    # single stray reading does not make an airing.
    settled: bool = False
    judged: bool = False  # the room has been looked at since the window opened
    done_at: datetime | None = None  # when the room first said "close"; it stays with that
    count: int = 1  # how many windows are open right now …
    covered: bool = False  # … and whether every one of them sits behind a closed cover
    count_at: datetime | None = None  # since when `seconds` is not yet counted
    # Open time per number of windows and whether they were covered.
    seconds: dict[tuple[int, bool], float] = field(default_factory=dict)
    mild: bool = False  # it is mild outdoors: no countdown (held with MILD_BAND)
    # Home Assistant was down during the session: when the window closed is not known.
    interrupted: bool = False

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

    @property
    def _mostly(self) -> tuple[int, bool]:
        now = (self.count, self.covered)
        return max(self.seconds, key=lambda key: self.seconds[key], default=now)

    @property
    def windows(self) -> int:
        """The number of windows that were open for most of the session."""
        return self._mostly[0]

    @property
    def steady(self) -> bool:
        """Whether the same windows were open, covered or not, nearly all the time."""
        total = sum(self.seconds.values())
        return not total or self.seconds[self._mostly] >= STEADY_SHARE * total

    @property
    def now(self) -> Opening:
        """How the windows are open right now, as far as contact and covers tell."""
        return Opening.COVERED if self.covered else self.position

    @property
    def label(self) -> Opening:
        """How the windows were open for most of the session, as far as known."""
        return Opening.COVERED if self._mostly[1] else self.position


@dataclass
class Cluster:
    """A learned air exchange rate per minute at REFERENCE_DELTA, and how many sessions made it.

    Without sessions the rate means nothing; `learn.cluster_rate` derives one from what is known.
    """

    rate: float = 0.0
    sessions: int = 0


@dataclass
class Rates:
    """The rates of a room with a certain number of windows open, by how they are open."""

    open: Cluster = field(default_factory=Cluster)
    tilted: Cluster = field(default_factory=Cluster)
    covered: Cluster = field(default_factory=Cluster)
    # A rate far off the only known way of opening, seen once and waiting to be confirmed.
    candidate: float | None = None

    @property
    def sessions(self) -> int:
        """How many airings these rates are based on."""
        return self.open.sessions + self.tilted.sessions + self.covered.sessions


@dataclass(frozen=True)
class Airing:
    """The last finished airing."""

    closed_at: datetime
    minutes: float
    start_excess: float | None
    end_excess: float | None
    rate: float | None  # per minute at REFERENCE_DELTA; None if it taught nothing
    opening: Opening
    windows: int = 1


@dataclass
class Learned:
    """What a room has learned from its airings."""

    rates: dict[int, Rates] = field(default_factory=dict)  # by number of open windows
    rebound: float | None = None
    # Kelvin the room cools per minute and per kelvin between room and outdoors.
    drop: float | None = None
    days: int = 0
    last_day: str | None = None
    last: Airing | None = None

    @property
    def sessions(self) -> int:
        """How many airings taught the room a rate."""
        return sum(rates.sessions for rates in self.rates.values())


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
    # Held with the bands above, so a value on a threshold does not flip the state.
    humid: bool = False
    very_humid: bool = False
    condensing: bool = False
    dripping: bool = False  # the dew point is CONDENSATION_HIGH above the pane
    helps: bool = False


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
