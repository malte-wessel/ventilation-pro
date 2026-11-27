"""Removing rooms and the integration leaves nothing behind; restarts keep what rooms know."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.ventilation_pro.const import DOMAIN
from custom_components.ventilation_pro.controller import RoomController
from custom_components.ventilation_pro.store import VentilationStore
from tests.python.conftest import (
    KITCHEN_WINDOW,
    Setup,
    advance,
    house_entry,
    room_id,
    set_air,
    set_contact,
    set_outdoor,
)

ROOM = "sensor.kitchen_ventilation"


def stored_room(**overrides: Any) -> dict[str, Any]:
    """A stored room that has learned a fast rate with one window open."""
    nothing = {"rate": 0.0, "sessions": 0}
    learned = {
        "rates": {
            "1": {"open": {"rate": 0.06, "sessions": 3}, "tilted": nothing, "covered": nothing}
        },
        "rebound": 0.2,
        "drop": None,
        "days": 2,
        "last_day": "2026-01-09",
        "last": None,
    }
    room: dict[str, Any] = {
        "replayed": True,
        "learned": learned,
        "session": None,
        "rebound": None,
        "closed_at": None,
        "humid": False,
        "condensing": False,
        "helps": False,
        "openings": {},
        "closed_covers": [],
    }
    return {**room, **overrides}


def store_of(rooms: dict[str, dict[str, Any]], *, minor: int = 3) -> dict[str, Any]:
    """The store file with these rooms."""
    data = {"rooms": rooms, "saved_at": None}
    return {"version": 1, "minor_version": minor, "key": DOMAIN, "data": data}


async def test_removing_the_integration_removes_everything(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_house()
    await advance(hass, freezer, 60)
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert DOMAIN in hass_storage

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) == []
    assert dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id) == []
    assert DOMAIN not in hass_storage
    assert hass.states.get(ROOM) is None


async def test_a_report_while_the_integration_is_removed_does_not_bring_the_store_back(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_house()
    await advance(hass, freezer, 60)
    flush = VentilationStore.async_flush

    async def flush_then_report(store: VentilationStore) -> None:
        await flush(store)
        set_contact(hass, KITCHEN_WINDOW, is_open=True)  # a contact reports right then

    with patch.object(VentilationStore, "async_flush", flush_then_report):
        assert await hass.config_entries.async_remove(entry.entry_id)
    await advance(hass, freezer, 120)
    assert DOMAIN not in hass_storage


async def test_removing_a_room_removes_its_device_entities_and_stored_state(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = await setup_house()
    kitchen = room_id(entry, "Kitchen")
    hall = room_id(entry, "Hall")

    assert hass.config_entries.async_remove_subentry(entry, kitchen)
    await hass.async_block_till_done(wait_background_tasks=True)
    remaining = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert all(e.config_subentry_id != kitchen for e in remaining)
    assert any(e.config_subentry_id == hall for e in remaining)
    assert (
        dr.async_get(hass).async_get_device_by_identifier((DOMAIN, kitchen), entry.entry_id) is None
    )
    assert hass.states.get(ROOM) is None
    assert set(hass_storage[DOMAIN]["data"]["rooms"]) == {hall}


async def test_what_a_room_learned_survives_a_restart(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    hass_storage[DOMAIN] = store_of({kitchen: stored_room()})
    await setup_house(entry)
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    fast = hass.states.get(ROOM)
    assert fast is not None
    assert fast.attributes["minutes"] == 5  # the learned rate, not the seed's 8 minutes

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ROOM).attributes["minutes"] == 5  # type: ignore[union-attr]
    assert (
        hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]["rates"]["1"]["open"]["sessions"]
        == 3
    )


async def test_a_running_airing_survives_a_restart(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_house()
    set_air(hass, "kitchen", excess=7.3)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 120)
    assert hass.states.get(ROOM).attributes["remaining_minutes"] == 6  # type: ignore[union-attr]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    room = hass.states.get(ROOM)
    assert room is not None
    assert room.state == "airing"
    assert room.attributes["remaining_minutes"] == 6  # counted from when the window opened
    await advance(hass, freezer, 6 * 60)
    assert hass.states.get(ROOM).state == "close"  # type: ignore[union-attr]


async def test_a_window_closed_while_home_assistant_was_down_teaches_nothing(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_house()
    kitchen = room_id(entry, "Kitchen")
    set_air(hass, "kitchen", excess=7.0)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    for minute in range(1, 5):
        await advance(hass, freezer, 60)
        set_air(hass, "kitchen", excess=7.0 * 0.94**minute)
        await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    freezer.tick(26 * 60)  # down for 26 minutes; the window was closed after one of them
    set_contact(hass, KITCHEN_WINDOW, is_open=False)
    set_air(hass, "kitchen", excess=5.4)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await advance(hass, freezer, 180)
    await advance(hass, freezer, 60)
    learned = hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]
    assert learned["last"] is not None  # it was an airing
    assert learned["last"]["rate"] is None  # of unknown length: no rate from it
    assert learned["rates"] == {}


async def test_a_short_restart_does_not_spoil_a_running_airing(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_house()
    kitchen = room_id(entry, "Kitchen")
    set_air(hass, "kitchen", excess=7.0)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    await hass.async_block_till_done()
    for minute in range(1, 6):
        await advance(hass, freezer, 60)
        set_air(hass, "kitchen", excess=7.0 * 0.94**minute)
        await hass.async_block_till_done()
        if minute == 2:  # a restart of a minute in between
            assert await hass.config_entries.async_unload(entry.entry_id)
            freezer.tick(60)
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
    set_contact(hass, KITCHEN_WINDOW, is_open=False)
    await advance(hass, freezer, 180)
    await advance(hass, freezer, 60)
    learned = hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]
    assert learned["rates"]["1"]["open"]["sessions"] == 1


async def test_reports_do_not_postpone_the_write(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_house()
    kitchen = room_id(entry, "Kitchen")
    await advance(hass, freezer, 60)
    hass_storage.pop(DOMAIN)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)  # a session starts: worth a prompt write
    for step in range(5):  # … and the sensors keep reporting every ten seconds
        await advance(hass, freezer, 10)
        set_air(hass, "kitchen", humidity=45.0 - 0.1 * step)
    assert DOMAIN in hass_storage
    assert hass_storage[DOMAIN]["data"]["rooms"][kitchen]["session"] is not None


async def test_a_window_left_open_does_not_keep_writing(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_outdoor(hass, 19.0, 60.0)
    set_contact(hass, KITCHEN_WINDOW, is_open=True)
    writes: list[int] = []
    to_write = VentilationStore._to_write

    def count(store: VentilationStore) -> Any:
        writes.append(1)
        return to_write(store)

    with patch.object(VentilationStore, "_to_write", count):
        for minute in range(60):  # the first hour its samples may still teach something
            await advance(hass, freezer, 60)
            set_air(hass, "kitchen", humidity=45.0 + 0.01 * minute)
        first_hour = len(writes)
        for minute in range(300):  # after that there is nothing worth keeping
            await advance(hass, freezer, 60)
            set_air(hass, "kitchen", humidity=46.0 + 0.01 * minute)
    assert first_hour <= 14  # every five minutes at most
    assert len(writes) - first_hour <= 2


async def test_the_store_is_written_only_when_something_changed(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    await setup_house()
    await advance(hass, freezer, 60)
    written = hass_storage[DOMAIN]
    hass_storage.pop(DOMAIN)
    set_air(hass, "kitchen", humidity=50.0)  # a new reading changes nothing a room keeps
    await advance(hass, freezer, 10 * 60)
    assert DOMAIN not in hass_storage
    set_contact(hass, KITCHEN_WINDOW, is_open=True)  # a session does
    await advance(hass, freezer, 60)
    assert hass_storage[DOMAIN]["data"] != written["data"]


async def test_a_store_from_a_newer_version_is_refused_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    newer = {"version": 2, "minor_version": 1, "key": DOMAIN, "data": {"whatever": True}}
    hass_storage[DOMAIN] = newer
    entry = house_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert hass_storage[DOMAIN] == newer


async def test_a_store_from_a_newer_minor_version_is_refused_untouched_too(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    # Home Assistant would rewrite it at this, older, version: what the newer release added
    # would be gone, and that release would migrate its own data a second time.
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    newer = store_of({kitchen: stored_room(something_new=[1, 2])}, minor=99)
    newer["data"]["more"] = True
    hass_storage[DOMAIN] = newer
    before = json.dumps(newer, sort_keys=True)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert json.dumps(hass_storage[DOMAIN], sort_keys=True) == before


async def test_one_rooms_history_failing_does_not_keep_the_others_from_theirs(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    asked: list[str] = []

    async def learn(room: RoomController) -> bool:
        asked.append(room.name)
        if room.name == "Kitchen":
            raise RuntimeError("the recorder had a bad moment")
        return False

    with patch.object(RoomController, "async_learn_from_history", learn):
        entry = await setup_house()
    assert asked == ["Kitchen", "Hall"]
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ROOM).state == "idle"  # type: ignore[union-attr]


async def test_a_reload_brings_the_entities_back_with_what_the_rooms_say(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    entry = await setup_house()
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    seen: list[tuple[str | None, str | None]] = []

    @callback
    def note(event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        seen.append((old.state if old else None, new.state if new else None))

    stop = async_track_state_change_event(hass, [ROOM], note)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    stop()
    # Home Assistant itself makes an unloaded entity unavailable; it comes back as "due" at
    # once, not as "unavailable" a second time before the room has looked.
    assert seen == [("due", "unavailable"), ("unavailable", "due")]


async def test_a_store_from_an_older_minor_version_is_migrated(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    # 1.1 knew one open and one tilted rate per room, whatever was open
    old = {
        "replayed": True,
        "learned": {
            "open": {"rate": 0.06, "sessions": 3},
            "tilted": {"rate": 0.01, "sessions": 0},
            "rebound": 0.2,
            "drop": None,
            "days": 2,
            "last_day": "2026-01-09",
            "last": None,
        },
        "session": None,
        "rebound": None,
        "closed_at": None,
    }
    hass_storage[DOMAIN] = {
        "version": 1,
        "minor_version": 1,
        "key": DOMAIN,
        "data": {"rooms": {kitchen: old}},
    }
    await setup_house(entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass_storage[DOMAIN]["minor_version"] == 3
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    assert hass.states.get(ROOM).attributes["minutes"] == 5  # type: ignore[union-attr]
