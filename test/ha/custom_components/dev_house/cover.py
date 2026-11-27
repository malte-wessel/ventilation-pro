"""Shutters in front of some windows, moved like any cover or with `dev_house.set_cover`."""

from __future__ import annotations

from typing import Any

from homeassistant.components.cover import (
    ATTR_POSITION,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DevHouseConfigEntry
from .entity import ChannelEntity, device
from .house import ROOMS, Window
from .sim import Channel


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DevHouseConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One shutter per window that has one."""
    sim = entry.runtime_data
    async_add_entities(
        Shutter(sim.rooms[room.name].covers[window.object_id], room.name, window)
        for room in ROOMS
        for window in room.windows
        if window.cover
    )


class Shutter(ChannelEntity, CoverEntity):
    """A roller shutter with a position: 0 is closed, 100 open."""

    _attr_device_class = CoverDeviceClass.SHUTTER
    _attr_supported_features = (
        CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.SET_POSITION
    )

    def __init__(self, channel: Channel, room: str, window: Window) -> None:
        """Create the shutter."""
        dev = device(f"{window.object_id}_shutter", f"{window.name} shutter", "Shutter", room)
        super().__init__(channel, f"cover.{window.object_id}_shutter", dev, None)

    @property
    def current_cover_position(self) -> int:
        """How far it is open."""
        return int(self.value)

    @property
    def is_closed(self) -> bool:
        """Fully down."""
        return self.current_cover_position == 0

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Raise it."""
        self.channel.publish(100)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Lower it."""
        self.channel.publish(0)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Move it to a position."""
        self.channel.publish(int(kwargs[ATTR_POSITION]))
