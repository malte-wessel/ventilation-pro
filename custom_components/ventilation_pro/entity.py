"""Base entities: one device per room, and one for the house with what concerns all rooms."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .controller import RoomController


class PublishedEntity(Entity):
    """An entity that writes its state only when what it shows has changed.

    Rooms evaluate with every report of any of their sensors; most evaluations change nothing
    an entity shows, and every write is work for the state machine and the recorder.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _written: Any = None

    def _shown(self) -> Any:
        return (
            self.available,
            getattr(self, "native_value", None),
            getattr(self, "is_on", None),
            self.extra_state_attributes,
        )

    async def async_added_to_hass(self) -> None:
        """Remember what Home Assistant is about to write as the entity's first state."""
        self._written = self._shown()

    @callback
    def _publish(self) -> None:
        shown = self._shown()
        if shown != self._written:
            self._written = shown
            self.async_write_ha_state()


class RoomEntity(PublishedEntity):
    """An entity of a room."""

    def __init__(self, room: RoomController, key: str) -> None:
        """Attach the entity to the room's device."""
        self.room = room
        self._attr_unique_id = f"{room.room_id}_{key}"
        area = room.area_name
        device = DeviceInfo(
            identifiers={(DOMAIN, room.room_id)},
            manufacturer="Ventilation Pro",
            model="Room",
            entry_type=DeviceEntryType.SERVICE,
        )
        if area:
            device["suggested_area"] = area
        if area and area.casefold() == room.name.casefold():
            # A room named like its area is just "Ventilation": HA puts the area in front of
            # entity ids (kitchen_ventilation_dew_point).
            device["translation_key"] = "room"
        else:
            # Any other name is part of the device's: two rooms may share an area.
            device["translation_key"] = "named_room"
            device["translation_placeholders"] = {"room": room.name}
        self._attr_device_info = device

    @property
    def available(self) -> bool:
        """Available while the room and the outdoor side have values."""
        return self.room.evaluation is not None

    async def async_added_to_hass(self) -> None:
        """Follow the room's evaluations."""
        await super().async_added_to_hass()
        self.async_on_remove(self.room.add_listener(self._publish))


class HouseEntity(PublishedEntity):
    """An entity of the house device, updated after every evaluation of any room."""

    def __init__(self, entry: ConfigEntry, rooms: Iterable[RoomController], key: str) -> None:
        """Attach the entity to the house device."""
        self.rooms = list(rooms)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="Ventilation Pro",
            model="House",
            entry_type=DeviceEntryType.SERVICE,
            translation_key="house",
        )

    async def async_added_to_hass(self) -> None:
        """Follow every room's evaluations."""
        await super().async_added_to_hass()
        for room in self.rooms:
            self.async_on_remove(room.add_listener(self._publish))
