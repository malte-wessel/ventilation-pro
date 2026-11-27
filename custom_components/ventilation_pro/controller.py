"""One room in Home Assistant: reads its sources, runs the engine, keeps what it learns."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import logging
from math import inf
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_UNAVAILABLE
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONTACTS,
    CONF_COVER,
    CONF_DELTA_MIN,
    CONF_DEW_MARGIN,
    CONF_DOOR,
    CONF_ENTITY,
    CONF_GLASS_FACTOR,
    CONF_GLASS_FACTOR_COVERED,
    CONF_HUMIDITY,
    CONF_LIMIT_ABOVE_10,
    CONF_LIMIT_BELOW_0,
    CONF_LIMIT_BELOW_5,
    CONF_LIMIT_BELOW_10,
    CONF_MAX_DROP,
    CONF_OPEN_THRESHOLD,
    CONF_OUTDOOR_HUMIDITY,
    CONF_OUTDOOR_TEMPERATURE,
    CONF_PAIRS,
    CONF_POSITION_CONTACT,
    CONF_RH_TARGET,
    CONF_RH_TRIGGER,
    CONF_ROOM_TEMPERATURE,
    CONF_TEMPERATURE,
    DEFAULT_DELTA_MIN,
    DEFAULT_DEW_MARGIN,
    DEFAULT_GLASS_FACTOR,
    DEFAULT_LIMITS,
    DEFAULT_MAX_DROP,
    DEFAULT_OPEN_THRESHOLD,
    DEFAULT_RH_TARGET,
    DEFAULT_RH_TRIGGER,
    SECTION_LIMITS,
    SECTION_THRESHOLDS,
    TICK_IDLE,
    TICK_SESSION,
    UNAVAILABLE_GRACE,
)
from .engine.model import (
    END_DELAY,
    Evaluation,
    HouseConfig,
    Learned,
    Opening,
    Reading,
    RoomConfig,
    RoomState,
)
from .engine.replay import Layout, Source, collect
from .engine.room import step
from .engine.session import interrupt
from .history import async_learn_from_history
from .store import VentilationStore, room_to_dict, state_from_dict, structure
from .values import cover_closed, is_known, number_of, opening_of

_LOGGER = logging.getLogger(__name__)


def house_config(entry: ConfigEntry) -> HouseConfig:
    """Build the engine's house settings from the entry's options."""
    thresholds = entry.options.get(SECTION_THRESHOLDS, {})
    limits = {**DEFAULT_LIMITS, **entry.options.get(SECTION_LIMITS, {})}
    return HouseConfig(
        rh_trigger=thresholds.get(CONF_RH_TRIGGER, DEFAULT_RH_TRIGGER),
        rh_target=thresholds.get(CONF_RH_TARGET, DEFAULT_RH_TARGET),
        delta_min=thresholds.get(CONF_DELTA_MIN, DEFAULT_DELTA_MIN),
        dew_margin=thresholds.get(CONF_DEW_MARGIN, DEFAULT_DEW_MARGIN),
        open_threshold=limits.get(CONF_OPEN_THRESHOLD, DEFAULT_OPEN_THRESHOLD),
        limits=(
            (0.0, int(limits[CONF_LIMIT_BELOW_0])),
            (5.0, int(limits[CONF_LIMIT_BELOW_5])),
            (10.0, int(limits[CONF_LIMIT_BELOW_10])),
            (inf, int(limits[CONF_LIMIT_ABOVE_10])),
        ),
        max_drop=limits.get(CONF_MAX_DROP, DEFAULT_MAX_DROP),
    )


def temperature_unit(
    hass: HomeAssistant, entity_id: str, attributes: Mapping[str, Any]
) -> str | None:
    """Return the unit a source reports in: a climate's is the system's, a sensor's its own."""
    if entity_id.startswith("climate."):
        return hass.config.units.temperature_unit
    unit: str | None = attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    return unit


def read_number(hass: HomeAssistant, entity_id: str) -> Reading | None:
    """Read a source's number (temperatures in °C) with the time it was reported."""
    if (state := hass.states.get(entity_id)) is None:
        return None
    unit = temperature_unit(hass, entity_id, state.attributes)
    value = number_of(entity_id, state.state, state.attributes, unit)
    return None if value is None else Reading(value, state.last_reported)


class RoomController:
    """A room: its sources, its engine state and the listeners of its entities."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        subentry: ConfigSubentry,
        store: VentilationStore,
    ) -> None:
        """Read the room's settings and what it stored."""
        self.hass = hass
        self.room_id = subentry.subentry_id
        self.name = subentry.title
        data = subentry.data
        self.config = RoomConfig(
            house=house_config(entry),
            glass_factor=data.get(CONF_GLASS_FACTOR, DEFAULT_GLASS_FACTOR),
            glass_factor_covered=data.get(CONF_GLASS_FACTOR_COVERED),
        )
        self.layout = Layout(
            pairs=tuple((pair[CONF_TEMPERATURE], pair[CONF_HUMIDITY]) for pair in data[CONF_PAIRS]),
            outdoor_temperature=entry.options[CONF_OUTDOOR_TEMPERATURE],
            outdoor_humidity=entry.options[CONF_OUTDOOR_HUMIDITY],
            contacts=tuple(
                Source(contact[CONF_ENTITY], bool(contact.get(CONF_DOOR)), contact.get(CONF_COVER))
                for contact in data.get(CONF_CONTACTS, [])
            ),
            room_temperature=data.get(CONF_ROOM_TEMPERATURE),
            position=data.get(CONF_POSITION_CONTACT),
        )
        # How many openings an airing with everything wide open uses.
        self.windows = collect(self.layout, {}, {}).windows
        self._store = store
        stored = store.room(self.room_id)
        self.state: RoomState = state_from_dict(stored)
        self._replayed = bool(stored and stored["replayed"])
        # What was open and which covers were closed when last known: an entity that becomes
        # unavailable gives no information, and neither does a restart.
        self._openings: dict[str, Opening] = {}
        self._closed_covers: set[str] = set()
        if stored:
            self._openings = {
                entity_id: Opening(opening)
                for entity_id, opening in stored["openings"].items()
                if entity_id in self.layout.openings
            }
            self._closed_covers = set(stored["closed_covers"]) & set(self.layout.covers)
        if store.downtime is not None and store.downtime > END_DELAY:
            # Home Assistant was away: when a window closed in the meantime is not known.
            interrupt(self.state)
        self.evaluation: Evaluation | None = None
        self.started = False
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._tick: CALLBACK_TYPE | None = None

    @property
    def area_name(self) -> str | None:
        """The area of the first humidity sensor, for the room device."""
        entity = er.async_get(self.hass).async_get(self.layout.pairs[0][1])
        if entity is None:
            return None
        area_id = entity.area_id
        if area_id is None and entity.device_id:
            device = dr.async_get(self.hass).async_get(entity.device_id)
            area_id = device.area_id if device else None
        area = ar.async_get(self.hass).async_get_area(area_id) if area_id else None
        return area.name if area else None

    @property
    def sources(self) -> tuple[str, ...]:
        """Every entity the room reads, the outdoor sensors included."""
        return (*self.layout.numbers, *self.layout.openings, *self.layout.covers)

    @property
    def learned(self) -> Learned:
        """What the room has learned so far."""
        return self.state.learned

    @callback
    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` after every evaluation; returns the function that stops it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @property
    def is_new(self) -> bool:
        """Whether the room has not looked at the recorder's history yet."""
        return not self._replayed

    @callback
    def async_start(self) -> None:
        """Follow the room's sources."""
        self._unsubs.append(
            async_track_state_change_event(self.hass, list(self.sources), self._on_source)
        )
        self.started = True
        self._evaluate()

    @callback
    def async_stop(self) -> None:
        """Stop following."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._tick:
            self._tick()
            self._tick = None
        self.started = False

    @callback
    def reset_learning(self) -> None:
        """Forget what the room learned; it starts from the seeds again."""
        self.state.learned = Learned()
        self.state.rebound = None
        if self.started:
            self._evaluate()

    async def async_forget(self) -> None:
        """Forget everything the room knows, in memory and on disk; it is a new room again.

        In memory too: until the entry reloads the room keeps evaluating, and would write what
        it still knew back into the store.
        """
        self.state = RoomState()
        self._replayed = False
        await self._store.async_drop(self.room_id)

    async def async_learn_from_history(self) -> bool:
        """Replace what the room learned by what the recorder's history teaches.

        A history that teaches nothing – no recorder, no airing that counts – leaves what the
        room knows untouched. Returns whether it taught something.
        """
        learned = await async_learn_from_history(
            self.hass,
            self.config,
            self.layout,
            dt_util.utcnow(),
            lambda entity_id, attributes: temperature_unit(self.hass, entity_id, attributes),
        )
        self._replayed = True
        taught = learned is not None and learned.sessions > 0
        if learned is not None and taught:
            _LOGGER.debug("%s: history taught %s", self.name, learned.rates)
            self.state.learned = learned
            self.state.rebound = None
        if self.started:
            self._evaluate()
        return taught

    @callback
    def _on_source(self, _event: Event[EventStateChangedData]) -> None:
        self._evaluate()

    @callback
    def _on_tick(self, _now: datetime) -> None:
        self._tick = None
        self._evaluate()

    def _read(self, now: datetime) -> dict[str, Reading]:
        """Read the sources' states: numbers, and what they say about contacts and covers.

        A contact or cover that is unavailable says nothing: it stays as it was last known, for
        UNAVAILABLE_GRACE. One that no longer exists, or has been gone longer, is closed.
        """
        numbers: dict[str, Reading] = {}
        for entity_id in self.layout.numbers:
            if (reading := read_number(self.hass, entity_id)) is not None:
                numbers[entity_id] = reading
        for entity_id in self.layout.openings:
            state = self._known(entity_id, now)
            if state is None:
                continue
            tilts = entity_id == self.layout.position
            opening = opening_of(state.state, tilts=tilts) if is_known(state.state) else None
            if opening is None:
                self._openings.pop(entity_id, None)
            else:
                self._openings[entity_id] = opening
        for entity_id in self.layout.covers:
            state = self._known(entity_id, now)
            if state is None:
                continue
            if is_known(state.state) and cover_closed(state.state, state.attributes):
                self._closed_covers.add(entity_id)
            else:
                self._closed_covers.discard(entity_id)
        return numbers

    def _known(self, entity_id: str, now: datetime) -> State | None:
        """Return the state to go by, or None to keep what was last known.

        A state that says nothing (unavailable) is returned only once it has said nothing for
        too long; an entity without any state gets a stand-in that says so at once.
        """
        state = self.hass.states.get(entity_id)
        if state is None:
            return State(entity_id, STATE_UNAVAILABLE)
        if is_known(state.state) or now - state.last_changed > UNAVAILABLE_GRACE:
            return state
        return None

    @callback
    def _evaluate(self) -> None:
        """Run the engine on the current states, store what changed and tell the entities."""
        now = dt_util.utcnow()
        numbers = self._read(now)
        before = self.state.learned.last
        inputs = collect(self.layout, numbers, self._openings, self._closed_covers)
        self.evaluation = step(self.config, self.state, inputs, now)
        learned = self.state.learned
        if (last := learned.last) is not None and last is not before:
            _LOGGER.debug(
                "%s: airing of %s min with %s window(s) %s, excess %s → %s g/m³, taught %s "
                "per min; now %s, rebound %s, drop %s",
                self.name,
                last.minutes,
                last.windows,
                last.opening,
                last.start_excess,
                last.end_excess,
                last.rate,
                learned.rates,
                learned.rebound,
                learned.drop,
            )
        stored = room_to_dict(
            self.state,
            replayed=self._replayed,
            openings=self._openings,
            closed_covers=self._closed_covers,
        )
        previous = self._store.room(self.room_id)
        if stored != previous:
            urgent = structure(stored) != structure(previous)
            self._store.put(self.room_id, stored, urgent=urgent)
        if self._tick:
            self._tick()
        tick = TICK_SESSION if self.state.session else TICK_IDLE
        self._tick = async_call_later(self.hass, tick, self._on_tick)
        for listener in list(self._listeners):
            listener()
