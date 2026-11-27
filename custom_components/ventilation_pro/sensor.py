"""The room's recommendation, its measurements and what it learned; the house's count."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VentilationConfigEntry
from .controller import RoomController
from .engine.learn import cluster_rate
from .engine.model import Evaluation, Opening, State
from .entity import HouseEntity, RoomEntity

GRAMS_PER_CUBIC_METER = "g/m³"
PER_HOUR = "1/h"


@dataclass(frozen=True, kw_only=True)
class MeasurementDescription(SensorEntityDescription):
    """A measurement of a room, read from its evaluation."""

    value: Callable[[Evaluation], float]


# Measurements are sensors of their own, not attributes of the recommendation: an attribute
# change writes a recorder row of the whole state. All but the dew point start disabled.
MEASUREMENTS: tuple[MeasurementDescription, ...] = (
    MeasurementDescription(
        key="dew_point",
        translation_key="dew_point",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value=lambda evaluation: evaluation.climate.dew_point,
    ),
    MeasurementDescription(
        key="glass_temperature",
        translation_key="glass_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_registry_enabled_default=False,
        value=lambda evaluation: evaluation.glass_temperature,
    ),
    MeasurementDescription(
        key="absolute_humidity",
        translation_key="absolute_humidity",
        device_class=SensorDeviceClass.ABSOLUTE_HUMIDITY,
        native_unit_of_measurement=GRAMS_PER_CUBIC_METER,
        entity_registry_enabled_default=False,
        value=lambda evaluation: evaluation.climate.absolute_humidity,
    ),
    MeasurementDescription(
        key="moisture_excess",
        translation_key="moisture_excess",
        native_unit_of_measurement=GRAMS_PER_CUBIC_METER,
        entity_registry_enabled_default=False,
        value=lambda evaluation: evaluation.climate.excess,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VentilationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Per room the recommendation and the diagnostic sensors; for the house the count."""
    rooms = entry.runtime_data.rooms
    for room_id, room in rooms.items():
        entities: list[SensorEntity] = [Ventilation(room), ExchangeRate(room), LastAiring(room)]
        entities += [Measurement(room, description) for description in MEASUREMENTS]
        async_add_entities(entities, config_subentry_id=room_id)
    async_add_entities([RoomsToVentilate(entry, rooms.values())])


class Ventilation(RoomEntity, SensorEntity):
    """What the room recommends: nothing, airing, keep airing, close – or that a window is open."""

    _attr_name = None  # the room's main entity carries the device's name
    _attr_translation_key = "ventilation"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, room: RoomController) -> None:
        """Create the room's main sensor."""
        super().__init__(room, "ventilation")
        self._attr_options = [str(state) for state in State]

    @property
    def native_value(self) -> str | None:
        """The recommendation."""
        evaluation = self.room.evaluation
        return str(evaluation.state) if evaluation else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """How long, why, how bad, and what the running airing waits for."""
        evaluation = self.room.evaluation
        if evaluation is None:
            return {}
        return {
            "minutes": evaluation.minutes,
            "remaining_minutes": evaluation.remaining_minutes,
            "reason": str(evaluation.reason),
            "severity": str(evaluation.severity),
            "waiting_for": str(evaluation.waiting_for) if evaluation.waiting_for else None,
            "target": None if evaluation.target is None else round(evaluation.target, 1),
            "opening": str(evaluation.opening),
        }


class Measurement(RoomEntity, SensorEntity):
    """One measurement of the room's air."""

    entity_description: MeasurementDescription
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, room: RoomController, description: MeasurementDescription) -> None:
        """Create the sensor."""
        super().__init__(room, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        """The value, in the steps the room's sensors resolve."""
        evaluation = self.room.evaluation
        return round(self.entity_description.value(evaluation), 1) if evaluation else None


class ExchangeRate(RoomEntity, SensorEntity):
    """How fast the room exchanges air with its windows open, as learned from its airings."""

    _attr_translation_key = "air_exchange_rate"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PER_HOUR
    _attr_suggested_display_precision = 1
    _attr_entity_registry_enabled_default = False

    def __init__(self, room: RoomController) -> None:
        """Create the sensor."""
        super().__init__(room, "air_exchange_rate")

    @property
    def available(self) -> bool:
        """What a room learned does not depend on its sensors reporting right now."""
        return self.room.started

    @property
    def native_value(self) -> float:
        """Air changes per hour with the windows open, at 20 K between room and outdoors."""
        return round(cluster_rate(self.room.learned, Opening.OPEN) * 60, 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The rates per opening and how well they are founded."""
        learned = self.room.learned
        return {
            "open_rate": round(cluster_rate(learned, Opening.OPEN) * 60, 2),
            "tilted_rate": round(cluster_rate(learned, Opening.TILTED) * 60, 2),
            "open_sessions": learned.open.sessions,
            "tilted_sessions": learned.tilted.sessions,
            "days": learned.days,
            "learned": bool(learned.open.sessions or learned.tilted.sessions),
            "rebound": None if learned.rebound is None else round(learned.rebound, 2),
            # K per hour and per kelvin between room and outdoors
            "temperature_drop": None if learned.drop is None else round(learned.drop * 60, 3),
        }


class LastAiring(RoomEntity, SensorEntity):
    """When the room was last aired, and what that airing did."""

    _attr_translation_key = "last_airing"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_registry_enabled_default = False

    def __init__(self, room: RoomController) -> None:
        """Create the sensor."""
        super().__init__(room, "last_airing")

    @property
    def available(self) -> bool:
        """The last airing does not depend on the room's sensors reporting right now."""
        return self.room.started

    @property
    def native_value(self) -> datetime | None:
        """When the last window was closed."""
        last = self.room.learned.last
        return last.closed_at if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Duration, moisture before and after, and the rate it taught (if any)."""
        last = self.room.learned.last
        if last is None:
            return {}
        return {
            "duration": last.minutes,
            "start_excess": None if last.start_excess is None else round(last.start_excess, 1),
            "end_excess": None if last.end_excess is None else round(last.end_excess, 1),
            "rate": None if last.rate is None else round(last.rate * 60, 2),
            "opening": str(last.opening),
        }


class RoomsToVentilate(HouseEntity, SensorEntity):
    """How many rooms are due for airing."""

    _attr_translation_key = "rooms_to_ventilate"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: VentilationConfigEntry, rooms: Iterable[RoomController]) -> None:
        """Create the house's count."""
        super().__init__(entry, rooms, "rooms_to_ventilate")

    def _due(self) -> list[str]:
        return [
            room.name
            for room in self.rooms
            if room.evaluation is not None and room.evaluation.state is State.DUE
        ]

    @property
    def native_value(self) -> int:
        """The number of rooms that are due."""
        return len(self._due())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Those rooms."""
        return {"rooms": self._due()}
