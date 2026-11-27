"""Removing rooms and the integration leaves nothing behind; restarts keep what rooms know."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.ventilation_pro.const import DOMAIN
from custom_components.ventilation_pro.store import VentilationStore
from tests.python.conftest import (
    KITCHEN_WINDOW,
    Setup,
    advance,
    house_entry,
    room_id,
    set_air,
    set_contact,
)

ROOM = "sensor.kitchen_ventilation"
LEARNED: dict[str, Any] = {
    "open": {"rate": 0.06, "sessions": 3},
    "tilted": {"rate": 0.01, "sessions": 0},
    "rebound": 0.2,
    "drop": None,
    "days": 2,
    "last_day": "2026-01-09",
    "last": None,
}


def stored_room(**overrides: Any) -> dict[str, Any]:
    room = {"replayed": True, "learned": LEARNED, "session": None, "rebound": None}
    return {**room, "closed_at": None, **overrides}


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
    hass_storage[DOMAIN] = {
        "version": 1,
        "minor_version": 1,
        "key": DOMAIN,
        "data": {"rooms": {kitchen: stored_room()}},
    }
    await setup_house(entry)
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    fast = hass.states.get(ROOM)
    assert fast is not None
    assert fast.attributes["minutes"] == 5  # the learned rate, not the seed's 8 minutes

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ROOM).attributes["minutes"] == 5  # type: ignore[union-attr]
    assert hass_storage[DOMAIN]["data"]["rooms"][kitchen]["learned"]["open"]["sessions"] == 3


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


async def test_a_store_from_a_newer_minor_version_still_loads(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    # A downgrade from a newer beta: unknown keys are ignored, known ones are used.
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    hass_storage[DOMAIN] = {
        "version": 1,
        "minor_version": 99,
        "key": DOMAIN,
        "data": {"rooms": {kitchen: stored_room(something_new=[1, 2])}},
    }
    await setup_house(entry)
    assert entry.state is ConfigEntryState.LOADED
    set_air(hass, "kitchen", humidity=63.0)
    await hass.async_block_till_done()
    assert hass.states.get(ROOM).attributes["minutes"] == 5  # type: ignore[union-attr]


async def test_a_store_from_an_older_minor_version_is_migrated(
    hass: HomeAssistant, setup_house: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = house_entry()
    kitchen = room_id(entry, "Kitchen")
    hass_storage[DOMAIN] = {
        "version": 1,
        "minor_version": 0,
        "key": DOMAIN,
        "data": {"rooms": {kitchen: stored_room()}},
    }
    await setup_house(entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass_storage[DOMAIN]["minor_version"] == 1
