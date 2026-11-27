"""Whether a room's panes are at risk of fogging, for automations."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VentilationConfigEntry
from .controller import RoomController
from .entity import RoomEntity

# The entities only read their room, which pushes; nothing to limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VentilationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Per room the condensation risk."""
    for room_id, room in entry.runtime_data.rooms.items():
        async_add_entities([CondensationRisk(room)], config_subentry_id=room_id)


class CondensationRisk(RoomEntity, BinarySensorEntity):
    """On while the room's dew point has reached its coldest pane."""

    _attr_translation_key = "condensation_risk"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, room: RoomController) -> None:
        """Create the sensor."""
        super().__init__(room, "condensation_risk")

    @property
    def is_on(self) -> bool | None:
        """Whether the pane would fog."""
        evaluation = self.room.evaluation
        return evaluation.condensation > 0 if evaluation else None
