"""Ventilation Pro – when to air a room and when to close the window again."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, UnsupportedStorageVersionError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from .config_flow import VentilationProConfigFlow
from .const import DOMAIN, SUBENTRY_ROOM
from .controller import RoomController
from .issues import SourceWatch
from .services import async_setup_services
from .store import VentilationStore

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


@dataclass
class VentilationData:
    """What a loaded entry holds: the store and one controller per room."""

    store: VentilationStore
    rooms: dict[str, RoomController]


type VentilationConfigEntry = ConfigEntry[VentilationData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the integration once per run: its actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: VentilationConfigEntry) -> bool:
    """Set up the house: one controller per room, entities, then start evaluating."""
    rooms_config = {
        subentry_id: subentry
        for subentry_id, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_ROOM
    }
    store = VentilationStore(hass)
    try:
        await store.async_load(set(rooms_config))
    except UnsupportedStorageVersionError as err:
        # Written by a newer version of the integration: refuse rather than misread it.
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="store_too_new") from err
    rooms = {
        subentry_id: RoomController(hass, entry, subentry, store)
        for subentry_id, subentry in rooms_config.items()
    }
    entry.runtime_data = VentilationData(store, rooms)
    running = hass.state is CoreState.running
    # After a reload the other integrations are up: say at once what is missing. During a start
    # they may still be loading.
    watch = SourceWatch(hass, entry, rooms.values(), at_once=running)

    async def _learn(new_rooms: list[RoomController]) -> None:
        # One room after the other: each replay reads ten days of several sensors.
        for room in new_rooms:
            try:
                await room.async_learn_from_history()
            except Exception:  # one room's history must not keep the others from theirs
                _LOGGER.exception("Could not learn from the history of %s", room.name)

    @callback
    def _start(_hass: HomeAssistant | None = None) -> None:
        for room in rooms.values():
            room.async_start()
        watch.async_start()
        if new_rooms := [room for room in rooms.values() if room.is_new]:
            entry.async_create_background_task(hass, _learn(new_rooms), f"{DOMAIN}_history")

    if running:
        # A reload: evaluate first, so the entities come back with what the rooms say and not
        # as "unavailable" for a moment more.
        _start()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    else:
        # Sensors and contacts of other integrations exist once Home Assistant has started.
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        entry.async_on_unload(async_at_started(hass, _start))
    entry.async_on_unload(watch.async_stop)
    for room in rooms.values():
        entry.async_on_unload(room.async_stop)
    # Options and rooms (subentries) change what exists: reload.
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: VentilationConfigEntry) -> None:
    """Reload on option and room changes."""
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: VentilationConfigEntry) -> bool:
    """Unload the platforms, stop the rooms, then save.

    The rooms stop before the last write: one that still evaluated afterwards would schedule
    another write, which brings the store back after a removal and overwrites it after a reload.
    """
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        for room in entry.runtime_data.rooms.values():
            room.async_stop()
        await entry.runtime_data.store.async_flush()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, _entry: ConfigEntry) -> None:
    """Delete the stored rooms once the integration is removed."""
    await VentilationStore(hass).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring an entry of an older minor version up to date.

    An entry of a newer major version never gets here: Home Assistant refuses it. One of a newer
    minor version is left as it is – lowering it would make the newer release migrate it again.
    """
    if entry.minor_version < VentilationProConfigFlow.MINOR_VERSION:
        hass.config_entries.async_update_entry(
            entry, minor_version=VentilationProConfigFlow.MINOR_VERSION
        )
    return True
