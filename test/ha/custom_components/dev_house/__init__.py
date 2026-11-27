"""Dev House – a simulated house with moist air and battery sensors, for the dev instance only.

Configured with `dev_house:` in configuration.yaml (options `speed`, `door_traffic`); the entry is
imported from there. Never shipped: the integration under test is ventilation_pro.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import random

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import area_registry as ar, config_validation as cv
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.typing import ConfigType
import probatio as vol

from .const import CONF_DOOR_TRAFFIC, CONF_SPEED, DOMAIN, TICK
from .house import FRONT_DOOR, ROOMS
from .sim import CLOSED, OPEN, TILTED, Channel, Simulation

PLATFORMS = [Platform.BINARY_SENSOR, Platform.COVER, Platform.SENSOR]

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Optional(CONF_SPEED, default=1.0): vol.All(
                    vol.Coerce(float), vol.Range(min=0.1, max=360)
                ),
                vol.Optional(CONF_DOOR_TRAFFIC, default=True): cv.boolean,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)

type DevHouseConfigEntry = ConfigEntry[Simulation]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Import the YAML options as the config entry and register the simulator's actions."""
    if DOMAIN in config:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=dict(config[DOMAIN])
            )
        )
    _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DevHouseConfigEntry) -> bool:
    """Create the areas, start the simulation, add the devices."""
    areas = ar.async_get(hass)
    for room in ROOMS:
        if areas.async_get_area_by_name(room.name) is None:
            areas.async_create(room.name, icon=room.icon)
    sim = Simulation()
    entry.runtime_data = sim
    hass.data[DOMAIN] = sim
    speed = float(entry.data.get(CONF_SPEED, 1.0))

    @callback
    def _tick(_now: datetime) -> None:
        sim.step(TICK.total_seconds() * speed)

    entry.async_on_unload(async_track_time_interval(hass, _tick, TICK))
    if entry.data.get(CONF_DOOR_TRAFFIC, True):
        _walk_through_the_front_door(hass, entry, sim)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _link_area_sensors(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DevHouseConfigEntry) -> bool:
    """Unload the platforms."""
    hass.data.pop(DOMAIN, None)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _link_area_sensors(hass: HomeAssistant) -> None:
    """Show each room's temperature and humidity on its area (the entities exist by now)."""
    areas = ar.async_get(hass)
    for room in ROOMS:
        area = areas.async_get_area_by_name(room.name)
        if area is None:
            continue
        first = room.probes[0].object_id
        areas.async_update(
            area.id,
            temperature_entity_id=f"sensor.{first}_temperature",
            humidity_entity_id=f"sensor.{first}_humidity",
        )


def _walk_through_the_front_door(
    hass: HomeAssistant, entry: DevHouseConfigEntry, sim: Simulation
) -> None:
    """Every now and then someone opens the front door for a few seconds."""
    rng = random.Random(11)
    timers: dict[str, object] = {}

    @callback
    def _close(_now: datetime) -> None:
        sim.set_window(FRONT_DOOR, CLOSED)
        _schedule()

    @callback
    def _open(_now: datetime) -> None:
        if sim.room_of_window(FRONT_DOOR).windows[FRONT_DOOR] != CLOSED:
            _schedule()  # held open by hand: leave it
            return
        sim.set_window(FRONT_DOOR, OPEN)
        timers["timer"] = async_call_later(hass, rng.uniform(2, 4), _close)

    def _schedule() -> None:
        timers["timer"] = async_call_later(hass, rng.uniform(8 * 60, 20 * 60), _open)

    @callback
    def _cancel() -> None:
        if cancel := timers.get("timer"):
            cancel()  # type: ignore[operator]

    _schedule()
    entry.async_on_unload(_cancel)


def _object_id(entity_id: str) -> str:
    return entity_id.split(".", 1)[1]


def _channels(sim: Simulation) -> dict[str, Channel]:
    """Every sensor channel by the object id of its entity."""
    channels = {
        "outdoor_temperature": sim.outdoor_temperature_channel,
        "outdoor_humidity": sim.outdoor_humidity_channel,
    }
    for room in sim.rooms.values():
        for object_id, probe in room.probes.items():
            channels[f"{object_id}_temperature"] = probe.temperature_channel
            channels[f"{object_id}_humidity"] = probe.humidity_channel
    return channels


def _register_services(hass: HomeAssistant) -> None:
    def sim() -> Simulation:
        found: Simulation = hass.data[DOMAIN]
        return found

    async def set_window(call: ServiceCall) -> None:
        """Move windows and doors; without a position they toggle between closed and open."""
        for entity_id in call.data[ATTR_ENTITY_ID]:
            object_id = _object_id(entity_id)
            now = sim().room_of_window(object_id).windows[object_id]
            position = call.data.get("position") or (OPEN if now == CLOSED else CLOSED)
            sim().set_window(object_id, position)

    async def set_cover(call: ServiceCall) -> None:
        """Move shutters; the cover entities take the usual cover actions as well."""
        for entity_id in call.data[ATTR_ENTITY_ID]:
            window = _object_id(entity_id).removesuffix("_shutter")
            sim().set_cover(window, call.data["position"])

    async def set_outdoor(call: ServiceCall) -> None:
        sim().set_outdoor(call.data.get("temperature"), call.data.get("humidity"))

    async def add_moisture(call: ServiceCall) -> None:
        """A shower, cooking, laundry: water into a room's air at once."""
        sim().rooms[call.data["room"]].humidity += call.data["amount"]

    async def drop_sensor(call: ServiceCall) -> None:
        """Make sensors unavailable for a while, like an empty battery or a lost connection."""
        channels = _channels(sim())
        dropped = [channels[_object_id(entity_id)] for entity_id in call.data[ATTR_ENTITY_ID]]
        for channel in dropped:
            channel.available = False
            channel.notify()

        @callback
        def _back(_now: datetime) -> None:
            for channel in dropped:
                channel.available = True
                channel.notify()

        async_call_later(hass, timedelta(seconds=call.data["seconds"]), _back)

    entity_ids = vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_ids}, extra=vol.ALLOW_EXTRA)
    hass.services.async_register(
        DOMAIN,
        "set_window",
        set_window,
        vol.All(
            entity_ids,
            vol.Schema(
                {vol.Optional("position"): vol.In([CLOSED, TILTED, OPEN])}, extra=vol.ALLOW_EXTRA
            ),
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "set_cover",
        set_cover,
        vol.All(
            entity_ids,
            vol.Schema(
                {vol.Required("position"): vol.All(int, vol.Range(min=0, max=100))},
                extra=vol.ALLOW_EXTRA,
            ),
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "set_outdoor",
        set_outdoor,
        vol.Schema(
            {
                vol.Optional("temperature"): vol.All(vol.Coerce(float), vol.Range(min=-30, max=40)),
                vol.Optional("humidity"): vol.All(vol.Coerce(float), vol.Range(min=5, max=100)),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "add_moisture",
        add_moisture,
        vol.Schema(
            {
                vol.Required("room"): vol.In([room.name for room in ROOMS]),
                vol.Optional("amount", default=4.0): vol.All(
                    vol.Coerce(float), vol.Range(min=0.1, max=15)
                ),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "drop_sensor",
        drop_sensor,
        vol.All(
            entity_ids,
            vol.Schema(
                {vol.Optional("seconds", default=120): vol.All(int, vol.Range(min=1, max=7200))},
                extra=vol.ALLOW_EXTRA,
            ),
        ),
    )
