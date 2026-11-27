"""Temperature and humidity of the room sensors, window handles and the outdoor station."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DevHouseConfigEntry
from .entity import ChannelEntity, device
from .house import ROOMS
from .sim import CLOSED, OPEN, TILTED, Channel


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DevHouseConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Per room sensor temperature and humidity; handles; the outdoor station."""
    sim = entry.runtime_data
    entities: list[SensorEntity] = []
    for room in ROOMS:
        state = sim.rooms[room.name]
        for probe in room.probes:
            dev = device(probe.object_id, probe.name, "Temperature and Humidity Sensor", room.name)
            channels = state.probes[probe.object_id]
            entities.append(
                Temperature(
                    channels.temperature_channel, f"sensor.{probe.object_id}_temperature", dev
                )
            )
            entities.append(
                Humidity(channels.humidity_channel, f"sensor.{probe.object_id}_humidity", dev)
            )
        for window in room.windows:
            if window.handle:
                dev = device(
                    f"{window.object_id}_handle", f"{window.name} handle", "Handle", room.name
                )
                entities.append(
                    Handle(
                        state.handles[window.object_id], f"sensor.{window.object_id}_handle", dev
                    )
                )
    outdoor = device("weather_station", "Weather station", "Weather Station", "Garden")
    entities.append(
        Temperature(sim.outdoor_temperature_channel, "sensor.outdoor_temperature", outdoor)
    )
    entities.append(Humidity(sim.outdoor_humidity_channel, "sensor.outdoor_humidity", outdoor))
    async_add_entities(entities)


class Temperature(ChannelEntity, SensorEntity):
    """A temperature a device reports."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, channel: Channel, entity_id: str, dev: DeviceInfo) -> None:
        """Create the sensor."""
        super().__init__(channel, entity_id, dev, "Temperature")

    @property
    def native_value(self) -> float:
        """The last report."""
        return float(self.value)


class Humidity(ChannelEntity, SensorEntity):
    """A relative humidity a device reports."""

    _attr_device_class = SensorDeviceClass.HUMIDITY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, channel: Channel, entity_id: str, dev: DeviceInfo) -> None:
        """Create the sensor."""
        super().__init__(channel, entity_id, dev, "Humidity")

    @property
    def native_value(self) -> float:
        """The last report."""
        return float(self.value)


class Handle(ChannelEntity, SensorEntity):
    """A window handle that tells tilted from open."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [CLOSED, TILTED, OPEN]
    _attr_icon = "mdi:window-closed-variant"

    def __init__(self, channel: Channel, entity_id: str, dev: DeviceInfo) -> None:
        """Create the sensor."""
        super().__init__(channel, entity_id, dev, None)

    @property
    def native_value(self) -> str:
        """Closed, tilted or open."""
        return str(self.value)
