"""Persistence: per room what it learned and the session that is running."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, TypedDict

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import SAVE_DELAY_SECONDS, STORAGE_KEY, STORAGE_MINOR_VERSION, STORAGE_VERSION
from .engine.model import (
    Airing,
    Cluster,
    Learned,
    Opening,
    Rebound,
    RoomState,
    Sample,
    Session,
)


class RoomDict(TypedDict):
    """One room as stored."""

    # Whether the room has looked at the recorder's history (once, when it is new).
    replayed: bool
    learned: dict[str, Any]
    session: dict[str, Any] | None
    rebound: dict[str, Any] | None
    closed_at: str | None


class StoreData(TypedDict):
    """The whole store, rooms by subentry id."""

    rooms: dict[str, RoomDict]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _sample_to_dict(sample: Sample) -> dict[str, Any]:
    return {
        "at": sample.at.isoformat(),
        "excess": sample.excess,
        "temperature": sample.temperature,
        "outdoor": sample.outdoor,
        "fresh": sample.fresh,
    }


def _sample_from_dict(data: dict[str, Any]) -> Sample:
    return Sample(
        at=datetime.fromisoformat(data["at"]),
        excess=data["excess"],
        temperature=data["temperature"],
        outdoor=data["outdoor"],
        fresh=data["fresh"],
    )


def _learned_to_dict(learned: Learned) -> dict[str, Any]:
    last = learned.last
    return {
        "open": {"rate": learned.open.rate, "sessions": learned.open.sessions},
        "tilted": {"rate": learned.tilted.rate, "sessions": learned.tilted.sessions},
        "rebound": learned.rebound,
        "drop": learned.drop,
        "days": learned.days,
        "last_day": learned.last_day,
        "last": None
        if last is None
        else {
            "closed_at": last.closed_at.isoformat(),
            "minutes": last.minutes,
            "start_excess": last.start_excess,
            "end_excess": last.end_excess,
            "rate": last.rate,
            "opening": str(last.opening),
        },
    }


def _learned_from_dict(data: dict[str, Any]) -> Learned:
    learned = Learned()
    for name in ("open", "tilted"):
        if cluster := data.get(name):
            setattr(learned, name, Cluster(cluster["rate"], cluster["sessions"]))
    learned.rebound = data.get("rebound")
    learned.drop = data.get("drop")
    learned.days = data.get("days", 0)
    learned.last_day = data.get("last_day")
    if last := data.get("last"):
        learned.last = Airing(
            closed_at=datetime.fromisoformat(last["closed_at"]),
            minutes=last["minutes"],
            start_excess=last["start_excess"],
            end_excess=last["end_excess"],
            rate=last["rate"],
            opening=Opening(last["opening"]),
        )
    return learned


def state_to_dict(state: RoomState, *, replayed: bool) -> RoomDict:
    """Serialize a room's state."""
    session = state.session
    rebound = state.rebound
    return {
        "replayed": replayed,
        "learned": _learned_to_dict(state.learned),
        "session": None
        if session is None
        else {
            "opened_at": session.opened_at.isoformat(),
            "start": _sample_to_dict(session.start) if session.start else None,
            "door_only": session.door_only,
            "stretch_at": _iso(session.stretch_at),
            "open_seconds": session.open_time.total_seconds(),
            "closed_at": _iso(session.closed_at),
            "samples": [_sample_to_dict(sample) for sample in session.samples],
            "position": str(session.position),
            "mixed": session.mixed,
            "done_at": _iso(session.done_at),
        },
        "rebound": None
        if rebound is None
        else {
            "closed_at": rebound.closed_at.isoformat(),
            "start_excess": rebound.start_excess,
            "end_excess": rebound.end_excess,
        },
        "closed_at": _iso(state.closed_at),
    }


def state_from_dict(data: RoomDict | None) -> RoomState:
    """Rebuild a room's state; a room without stored state starts fresh."""
    if not data:
        return RoomState()
    state = RoomState(learned=_learned_from_dict(data.get("learned", {})))
    if session := data.get("session"):
        state.session = Session(
            opened_at=datetime.fromisoformat(session["opened_at"]),
            start=_sample_from_dict(session["start"]) if session["start"] else None,
            door_only=session["door_only"],
            stretch_at=_dt(session["stretch_at"]),
            open_time=timedelta(seconds=session["open_seconds"]),
            closed_at=_dt(session["closed_at"]),
            samples=[_sample_from_dict(sample) for sample in session["samples"]],
            position=Opening(session["position"]),
            mixed=session["mixed"],
            done_at=_dt(session["done_at"]),
        )
    if rebound := data.get("rebound"):
        state.rebound = Rebound(
            closed_at=datetime.fromisoformat(rebound["closed_at"]),
            start_excess=rebound["start_excess"],
            end_excess=rebound["end_excess"],
        )
    state.closed_at = _dt(data.get("closed_at"))
    return state


class _Storage(Store[StoreData]):
    """The HA store with the schema migrations.

    Bump STORAGE_MINOR_VERSION for additive changes and fill the new keys here; bump
    STORAGE_VERSION for breaking ones and convert the old shape. Home Assistant refuses a store
    written by a newer major version.
    """

    async def _async_migrate_func(
        self,
        old_major_version: int,  # noqa: ARG002 – 1.1 is the first shape, nothing to convert yet
        old_minor_version: int,  # noqa: ARG002
        old_data: dict[str, Any],
    ) -> StoreData:
        return {"rooms": old_data.get("rooms", {})}


@dataclass
class VentilationStore:
    """Loads and saves the rooms."""

    hass: HomeAssistant
    data: StoreData = field(default_factory=lambda: StoreData(rooms={}))
    _store: Store[StoreData] = field(init=False)

    def __post_init__(self) -> None:
        """Create the underlying store."""
        self._store = _Storage(
            self.hass, STORAGE_VERSION, STORAGE_KEY, minor_version=STORAGE_MINOR_VERSION
        )

    async def async_load(self, room_ids: set[str]) -> None:
        """Load from disk and drop rooms that no longer exist."""
        loaded = await self._store.async_load()
        if loaded is not None:
            self.data = loaded
        rooms = self.data["rooms"]
        removed = set(rooms) - room_ids
        for room_id in removed:
            del rooms[room_id]
        if removed:  # a room was removed: its state goes from disk too, not just at the next save
            await self._store.async_save(self.data)

    def room(self, room_id: str) -> RoomDict | None:
        """Return the stored room; None for a room that is new."""
        return self.data["rooms"].get(room_id)

    def put(self, room_id: str, room: RoomDict) -> None:
        """Keep a room's state and schedule a write to disk."""
        self.data["rooms"][room_id] = room
        self._store.async_delay_save(lambda: self.data, SAVE_DELAY_SECONDS)

    async def async_drop(self, room_id: str) -> None:
        """Forget a room and write at once (used while the entry is not loaded)."""
        self.data["rooms"].pop(room_id, None)
        await self._store.async_save(self.data)

    async def async_flush(self) -> None:
        """Write now (on unload, so a reload starts from the latest state)."""
        await self._store.async_save(self.data)

    async def async_remove(self) -> None:
        """Delete the data from disk (the integration was removed)."""
        await self._store.async_remove()
