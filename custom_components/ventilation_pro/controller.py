"""One room in Home Assistant: reads its sources, runs the engine, keeps what it learns."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import logging
from math import inf

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONTACTS,
    CONF_DELTA_MIN,
    CONF_DEW_MARGIN,
    CONF_DOOR,
    CONF_ENTITY,
    CONF_GLASS_FACTOR,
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
)
from .engine.model import Evaluation, HouseConfig, Learned, Opening, Reading, RoomConfig, RoomState
from .engine.replay import Layout, collect
from .engine.room import step
from .history import async_learn_from_history
from .store import VentilationStore, state_from_dict, state_to_dict
from .values import number_of, opening_of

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
        )
        self.layout = Layout(
            pairs=tuple((pair[CONF_TEMPERATURE], pair[CONF_HUMIDITY]) for pair in data[CONF_PAIRS]),
            outdoor_temperature=entry.options[CONF_OUTDOOR_TEMPERATURE],
            outdoor_humidity=entry.options[CONF_OUTDOOR_HUMIDITY],
            contacts=tuple(
                (contact[CONF_ENTITY], bool(contact.get(CONF_DOOR)))
                for contact in data.get(CONF_CONTACTS, [])
            ),
            room_temperature=data.get(CONF_ROOM_TEMPERATURE),
            position=data.get(CONF_POSITION_CONTACT),
        )
        self._store = store
        stored = store.room(self.room_id)
        self.state: RoomState = state_from_dict(stored)
        self._replayed = bool(stored and stored["replayed"])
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
        return (*self.layout.numbers, *self.layout.openings)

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

    async def async_learn_from_history(self) -> None:
        """Replace what the room learned by what the recorder's history teaches."""
        learned = await async_learn_from_history(
            self.hass, self.config, self.layout, dt_util.utcnow()
        )
        self._replayed = True
        if learned is not None:
            _LOGGER.debug(
                "%s: history taught open %.4f (%d), tilted %.4f (%d), rebound %s, drop %s",
                self.name,
                learned.open.rate,
                learned.open.sessions,
                learned.tilted.rate,
                learned.tilted.sessions,
                learned.rebound,
                learned.drop,
            )
            self.state.learned = learned
            self.state.rebound = None
        if self.started:
            self._evaluate()

    @callback
    def _on_source(self, _event: Event[EventStateChangedData]) -> None:
        self._evaluate()

    @callback
    def _on_tick(self, _now: datetime) -> None:
        self._tick = None
        self._evaluate()

    def _read(self) -> tuple[dict[str, Reading], dict[str, Opening]]:
        """Read the sources' states: numbers with when they were reported, and what is open."""
        numbers: dict[str, Reading] = {}
        openings: dict[str, Opening] = {}
        for entity_id in self.layout.numbers:
            if (state := self.hass.states.get(entity_id)) is None:
                continue
            value = number_of(entity_id, state.state, state.attributes)
            if value is not None:
                numbers[entity_id] = Reading(value, state.last_reported)
        for entity_id in self.layout.openings:
            if (state := self.hass.states.get(entity_id)) is None:
                continue
            opening = opening_of(entity_id, state.state, tilts=entity_id == self.layout.position)
            if opening is not None:
                openings[entity_id] = opening
        return numbers, openings

    @callback
    def _evaluate(self) -> None:
        """Run the engine on the current states, store what changed and tell the entities."""
        now = dt_util.utcnow()
        numbers, openings = self._read()
        before = self.state.learned.last
        self.evaluation = step(
            self.config, self.state, collect(self.layout, numbers, openings), now
        )
        learned = self.state.learned
        if (last := learned.last) is not None and last is not before:
            _LOGGER.debug(
                "%s: airing of %s min, excess %s → %s g/m³, taught %s per min (%s); "
                "now open %.4f (%d), tilted %.4f (%d), rebound %s, drop %s",
                self.name,
                last.minutes,
                last.start_excess,
                last.end_excess,
                last.rate,
                last.opening,
                learned.open.rate,
                learned.open.sessions,
                learned.tilted.rate,
                learned.tilted.sessions,
                learned.rebound,
                learned.drop,
            )
        stored = state_to_dict(self.state, replayed=self._replayed)
        if stored != self._store.room(self.room_id):
            self._store.put(self.room_id, stored)
        if self._tick:
            self._tick()
        tick = TICK_SESSION if self.state.session else TICK_IDLE
        self._tick = async_call_later(self.hass, tick, self._on_tick)
        for listener in list(self._listeners):
            listener()
