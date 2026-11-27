"""Window and door contacts, moved with the `dev_house.set_window` action."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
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
    """One contact per window or door."""
    sim = entry.runtime_data
    async_add_entities(
        Contact(sim.rooms[room.name].contacts[window.object_id], room.name, window)
        for room in ROOMS
        for window in room.windows
    )


class Contact(ChannelEntity, BinarySensorEntity):
    """A window or door contact: on while tilted or open."""

    def __init__(self, channel: Channel, room: str, window: Window) -> None:
        """Create the contact."""
        dev = device(window.object_id, window.name, "Door and Window Sensor", room)
        super().__init__(channel, f"binary_sensor.{window.object_id}", dev, None)
        self._attr_device_class = (
            BinarySensorDeviceClass.DOOR if window.door else BinarySensorDeviceClass.WINDOW
        )

    @property
    def is_on(self) -> bool:
        """Not closed."""
        return bool(self.value)
