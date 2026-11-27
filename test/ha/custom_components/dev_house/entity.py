"""Base entity: belongs to a simulated device and writes a state when the device reports."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .sim import Channel


class ChannelEntity(Entity):
    """An entity that follows one channel of the simulation, with a fixed entity id."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, channel: Channel, entity_id: str, device: DeviceInfo, name: str | None
    ) -> None:
        """Pin the entity id, so it is the same in every fresh dev instance."""
        self.channel = channel
        self.entity_id = entity_id
        self._attr_unique_id = entity_id
        self._attr_device_info = device
        self._attr_name = name

    @property
    def available(self) -> bool:
        """Unavailable while the device is dropped."""
        return self.channel.available

    @property
    def value(self) -> Any:
        """What the device reported last."""
        return self.channel.value

    async def async_added_to_hass(self) -> None:
        """Follow the channel."""
        self.channel.listeners.append(self.async_write_ha_state)
        self.async_on_remove(lambda: self.channel.listeners.remove(self.async_write_ha_state))


def device(identifier: str, name: str, model: str, area: str) -> DeviceInfo:
    """Device info for a simulated device in an area."""
    return DeviceInfo(
        identifiers={(DOMAIN, identifier)},
        name=name,
        model=model,
        manufacturer="Dev House",
        suggested_area=area,
    )
