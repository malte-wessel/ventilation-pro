"""Actions on what rooms learned: forget it, or learn it again from the recorder's history."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
import probatio as vol

from .const import DOMAIN
from .controller import RoomController

SERVICE_RESET_LEARNING = "reset_learning"
SERVICE_RELEARN_FROM_HISTORY = "relearn_from_history"
ATTR_DEVICE_ID = "device_id"

SCHEMA = vol.Schema({vol.Optional(ATTR_DEVICE_ID): vol.All(cv.ensure_list, [cv.string])})


def _rooms(hass: HomeAssistant, call: ServiceCall) -> list[RoomController]:
    """Return the rooms a call means: those of the given devices, or all of them."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries or entries[0].state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    rooms: dict[str, RoomController] = entries[0].runtime_data.rooms
    if ATTR_DEVICE_ID not in call.data:
        return list(rooms.values())
    registry = dr.async_get(hass)
    wanted: list[RoomController] = []
    for device_id in call.data[ATTR_DEVICE_ID]:
        device = registry.async_get(device_id)
        room_ids = [
            identifier
            for domain, identifier in (device.identifiers if device else ())
            if domain == DOMAIN and identifier in rooms
        ]
        if not room_ids:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_a_room",
                translation_placeholders={"device": device_id},
            )
        wanted += [rooms[room_id] for room_id in room_ids]
    return wanted


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions (once per run, not per entry)."""

    async def reset_learning(call: ServiceCall) -> None:
        for room in _rooms(hass, call):
            room.reset_learning()

    async def relearn_from_history(call: ServiceCall) -> None:
        rooms = _rooms(hass, call)
        if "recorder" not in hass.config.components:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_recorder")
        for room in rooms:
            await room.async_learn_from_history()

    hass.services.async_register(DOMAIN, SERVICE_RESET_LEARNING, reset_learning, schema=SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_RELEARN_FROM_HISTORY, relearn_from_history, schema=SCHEMA
    )
