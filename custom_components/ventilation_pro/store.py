"""Persistence: per room what it learned, the session that is running, what was open last."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, TypedDict

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import UnsupportedStorageVersionError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    SAVE_DELAY_SAMPLES_SECONDS,
    SAVE_DELAY_SECONDS,
    STORAGE_KEY,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
)
from .engine.model import (
    END_DELAY,
    MAX_EVIDENCE,
    Airing,
    Climate,
    Cluster,
    Learned,
    Opening,
    Rates,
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
    # On which side of its thresholds the room is (they are held, see the engine's bands).
    humid: bool
    very_humid: bool
    condensing: bool
    dripping: bool
    helps: bool
    # What was open and which covers were closed when last known: a contact that becomes
    # unavailable, or a restart, does not close a window.
    openings: dict[str, str]
    closed_covers: list[str]


class StoreData(TypedDict):
    """The whole store, rooms by subentry id."""

    rooms: dict[str, RoomDict]
    # When it was written last; tells how long Home Assistant was not running.
    saved_at: str | None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _sample_to_dict(sample: Sample) -> dict[str, Any]:
    return {
        "at": sample.at.isoformat(),
        "excess": sample.excess,
        "temperature": sample.temperature,
        "fresh": sample.fresh,
    }


def _sample_from_dict(data: dict[str, Any]) -> Sample:
    return Sample(
        at=datetime.fromisoformat(data["at"]),
        excess=data["excess"],
        temperature=data["temperature"],
        fresh=data["fresh"],
    )


def _climate_to_dict(climate: Climate) -> dict[str, Any]:
    return {
        "at": climate.at.isoformat(),
        "temperature": climate.temperature,
        "humidity": climate.humidity,
        "absolute_humidity": climate.absolute_humidity,
        "dew_point": climate.dew_point,
        "outdoor_temperature": climate.outdoor_temperature,
        "outdoor_absolute_humidity": climate.outdoor_absolute_humidity,
        "fresh": climate.fresh,
    }


def _climate_from_dict(data: dict[str, Any]) -> Climate:
    return Climate(**{**data, "at": datetime.fromisoformat(data["at"])})


def _cluster(data: dict[str, Any]) -> Cluster:
    return Cluster(data["rate"], data["sessions"])


def _learned_to_dict(learned: Learned) -> dict[str, Any]:
    last = learned.last
    return {
        "rates": {
            str(windows): {
                **{
                    name: {"rate": cluster.rate, "sessions": cluster.sessions}
                    for name, cluster in (
                        ("open", rates.open),
                        ("tilted", rates.tilted),
                        ("covered", rates.covered),
                    )
                },
                "candidate": rates.candidate,
            }
            for windows, rates in learned.rates.items()
        },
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
            "windows": last.windows,
        },
    }


def _learned_from_dict(data: dict[str, Any]) -> Learned:
    learned = Learned(
        rates={
            int(windows): Rates(
                _cluster(rates["open"]),
                _cluster(rates["tilted"]),
                _cluster(rates["covered"]),
                rates.get("candidate"),
            )
            for windows, rates in data.get("rates", {}).items()
        },
        rebound=data.get("rebound"),
        drop=data.get("drop"),
        days=data.get("days", 0),
        last_day=data.get("last_day"),
    )
    if last := data.get("last"):
        learned.last = Airing(
            closed_at=datetime.fromisoformat(last["closed_at"]),
            minutes=last["minutes"],
            start_excess=last["start_excess"],
            end_excess=last["end_excess"],
            rate=last["rate"],
            opening=Opening(last["opening"]),
            windows=last["windows"],
        )
    return learned


def _session_to_dict(session: Session) -> dict[str, Any]:
    # Past the point where an airing can teach anything its samples are not worth a write: a
    # window left open all day would otherwise rewrite the store with every report.
    newest = session.samples[-1].at if session.samples else session.opened_at
    keep = newest - session.opened_at <= MAX_EVIDENCE + END_DELAY
    return {
        "opened_at": session.opened_at.isoformat(),
        "start": _climate_to_dict(session.start) if session.start else None,
        "door_only": session.door_only,
        "stretch_at": _iso(session.stretch_at),
        "open_seconds": session.open_time.total_seconds(),
        "closed_at": _iso(session.closed_at),
        "samples": [_sample_to_dict(sample) for sample in session.samples] if keep else [],
        "position": str(session.position),
        "mixed": session.mixed,
        "needed_at": _iso(session.needed_at),
        "peak": _sample_to_dict(session.peak) if session.peak else None,
        "settled": session.settled,
        "judged": session.judged,
        "done_at": _iso(session.done_at),
        "count": session.count,
        "covered": session.covered,
        "count_at": _iso(session.count_at),
        "seconds": [
            [count, covered, seconds] for (count, covered), seconds in session.seconds.items()
        ],
        "mild": session.mild,
        "interrupted": session.interrupted,
    }


def _session_from_dict(data: dict[str, Any]) -> Session:
    return Session(
        opened_at=datetime.fromisoformat(data["opened_at"]),
        start=_climate_from_dict(data["start"]) if data["start"] else None,
        door_only=data["door_only"],
        stretch_at=_dt(data["stretch_at"]),
        open_time=timedelta(seconds=data["open_seconds"]),
        closed_at=_dt(data["closed_at"]),
        samples=[_sample_from_dict(sample) for sample in data["samples"]],
        position=Opening(data["position"]),
        mixed=data["mixed"],
        needed_at=_dt(data["needed_at"]),
        peak=_sample_from_dict(data["peak"]) if data.get("peak") else None,
        settled=data.get("settled", True),
        judged=data.get("judged", True),
        done_at=_dt(data["done_at"]),
        count=data["count"],
        covered=data["covered"],
        count_at=_dt(data["count_at"]),
        seconds={(count, covered): seconds for count, covered, seconds in data["seconds"]},
        mild=data["mild"],
        interrupted=data["interrupted"],
    )


def room_to_dict(
    state: RoomState,
    *,
    replayed: bool,
    openings: dict[str, Opening],
    closed_covers: set[str],
) -> RoomDict:
    """Serialize a room: its engine state and what was open when last known."""
    rebound = state.rebound
    return {
        "replayed": replayed,
        "learned": _learned_to_dict(state.learned),
        "session": _session_to_dict(state.session) if state.session else None,
        "rebound": None
        if rebound is None
        else {
            "closed_at": rebound.closed_at.isoformat(),
            "start_excess": rebound.start_excess,
            "end_excess": rebound.end_excess,
        },
        "closed_at": _iso(state.closed_at),
        "humid": state.humid,
        "very_humid": state.very_humid,
        "condensing": state.condensing,
        "dripping": state.dripping,
        "helps": state.helps,
        "openings": {entity_id: str(opening) for entity_id, opening in openings.items()},
        "closed_covers": sorted(closed_covers),
    }


def state_from_dict(data: RoomDict | None) -> RoomState:
    """Rebuild a room's engine state; a room without stored state starts fresh."""
    if not data:
        return RoomState()
    state = RoomState(
        learned=_learned_from_dict(data["learned"]),
        closed_at=_dt(data["closed_at"]),
        humid=data["humid"],
        very_humid=data.get("very_humid", False),
        condensing=data["condensing"],
        dripping=data.get("dripping", False),
        helps=data["helps"],
    )
    if session := data["session"]:
        state.session = _session_from_dict(session)
    if rebound := data["rebound"]:
        state.rebound = Rebound(
            closed_at=datetime.fromisoformat(rebound["closed_at"]),
            start_excess=rebound["start_excess"],
            end_excess=rebound["end_excess"],
        )
    return state


def structure(room: RoomDict | None) -> dict[str, Any] | None:
    """Return a stored room without what changes with every report of a running session.

    What is left is worth a prompt write: what the room learned, a session starting or ending.
    """
    if room is None:
        return None
    session = room["session"]
    running = {"samples": None, "seconds": None, "count_at": None}
    return {**room, "session": session and {**session, **running}}


def _migrate_room(room: dict[str, Any], minor: int) -> None:
    """Bring one stored room from store 1.`minor` to the current minor version."""
    if minor < 2:
        # 1.2: rates per number of open windows and per cover; thresholds are held; the last
        # known openings are kept. 1.1 knew one open and one tilted rate, whatever was open.
        learned = room.setdefault("learned", {})
        nothing = {"rate": 0.0, "sessions": 0}
        was = {name: learned.pop(name, nothing) for name in ("open", "tilted")}
        learned["rates"] = (
            {"1": {**was, "covered": nothing}}
            if was["open"]["sessions"] or was["tilted"]["sessions"]
            else {}
        )
        if learned.get("last"):
            learned["last"]["windows"] = 1
        # The session's shape changed too much to carry a running airing over.
        room["session"] = None
        room.setdefault("rebound", None)
        room.setdefault("closed_at", None)
        room.setdefault("replayed", True)
        for key in ("humid", "very_humid", "condensing", "dripping", "helps"):
            room[key] = False
        room["openings"] = {}
        room["closed_covers"] = []
    if minor < 3 and room.get("session"):
        # 1.3: a session knows since when its room needed airing and how wet it was at most.
        # Before, every open window counted down, allowing for the moisture that returns from
        # the air at the opening: a session that is running during the update keeps doing so.
        session = room["session"]
        start = session["start"]
        session["needed_at"] = session["opened_at"]
        session["peak"] = start and {
            "at": start["at"],
            "excess": start["absolute_humidity"] - start["outdoor_absolute_humidity"],
            "temperature": start["temperature"],
            "fresh": start["fresh"],
        }
        session["settled"] = session["judged"] = True


class _Storage(Store[StoreData]):
    """The HA store with the schema migrations.

    Bump STORAGE_MINOR_VERSION for additive changes and fill the new keys here; bump
    STORAGE_VERSION for breaking ones and convert the old shape. A store written by a newer
    version, major or minor, is refused and left untouched.
    """

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> StoreData:
        if old_minor_version > STORAGE_MINOR_VERSION:
            # Home Assistant would write what this returns back at this, older, version: keys
            # the newer release added would be lost, and it would migrate its own data again.
            # A store from a newer release is left alone, like one of a newer major version.
            raise UnsupportedStorageVersionError(STORAGE_KEY, old_major_version, STORAGE_VERSION)
        rooms = old_data.get("rooms", {})
        for room in rooms.values():
            _migrate_room(room, old_minor_version)
        return {"rooms": rooms, "saved_at": old_data.get("saved_at")}


@dataclass
class VentilationStore:
    """Loads and saves the rooms."""

    hass: HomeAssistant
    data: StoreData = field(default_factory=lambda: StoreData(rooms={}, saved_at=None))
    # How long nothing was written before it was loaded: Home Assistant was not running, or
    # crashed. None for a store that did not exist.
    downtime: timedelta | None = None
    _store: Store[StoreData] = field(init=False)
    _write_at: float | None = field(default=None, init=False)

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
            saved_at = _dt(loaded.get("saved_at"))
            self.downtime = dt_util.utcnow() - saved_at if saved_at else timedelta.max
        rooms = self.data["rooms"]
        removed = set(rooms) - room_ids
        for room_id in removed:
            del rooms[room_id]
        if removed:  # a room was removed: its state goes from disk too, not just at the next save
            await self._async_save()

    def room(self, room_id: str) -> RoomDict | None:
        """Return the stored room; None for a room that is new."""
        return self.data["rooms"].get(room_id)

    def put(self, room_id: str, room: RoomDict, *, urgent: bool) -> None:
        """Keep a room's state and schedule a write to disk.

        The write is not pushed back by later calls: Home Assistant's delayed save postpones
        itself with every call, which a room that reports twice a minute would do forever.
        What a room learned or a session that started is `urgent`; new samples of a running
        session can wait longer.
        """
        self.data["rooms"][room_id] = room
        delay = SAVE_DELAY_SECONDS if urgent else SAVE_DELAY_SAMPLES_SECONDS
        when = self.hass.loop.time() + delay
        if self._write_at is None or when < self._write_at:
            self._write_at = when
            self._store.async_delay_save(self._to_write, delay)

    def _to_write(self) -> StoreData:
        self._write_at = None
        self.data["saved_at"] = dt_util.utcnow().isoformat()
        return self.data

    async def _async_save(self) -> None:
        await self._store.async_save(self._to_write())

    async def async_drop(self, room_id: str) -> None:
        """Forget a room and write at once."""
        self.data["rooms"].pop(room_id, None)
        await self._async_save()

    async def async_flush(self) -> None:
        """Write now (on unload, so a reload starts from the latest state)."""
        await self._async_save()

    async def async_remove(self) -> None:
        """Delete the data from disk (the integration was removed)."""
        await self._store.async_remove()
