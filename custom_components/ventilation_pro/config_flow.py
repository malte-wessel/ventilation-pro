"""Config flow (the house), options flow and the room subentry flow."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.exceptions import UnsupportedStorageVersionError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    EntityWithDeviceFilterSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)
import probatio as vol

from .const import (
    CONF_CONTACTS,
    CONF_COVER,
    CONF_DELTA_MIN,
    CONF_DEW_MARGIN,
    CONF_DOOR,
    CONF_ENTITY,
    CONF_GLASS_FACTOR,
    CONF_GLASS_FACTOR_COVERED,
    CONF_HUMIDITY,
    CONF_MAX_DROP,
    CONF_OPEN_THRESHOLD,
    CONF_OUTDOOR_HUMIDITY,
    CONF_OUTDOOR_TEMPERATURE,
    CONF_PAIRS,
    CONF_POSITION_CONTACT,
    CONF_RH_TARGET,
    CONF_RH_TRIGGER,
    CONF_ROOM_TEMPERATURE,
    CONF_TEMPERATURE,
    DEFAULT_DELTA_MIN,
    DEFAULT_DEW_MARGIN,
    DEFAULT_GLASS_FACTOR,
    DEFAULT_LIMITS,
    DEFAULT_MAX_DROP,
    DEFAULT_OPEN_THRESHOLD,
    DEFAULT_RH_TARGET,
    DEFAULT_RH_TRIGGER,
    DOMAIN,
    SECTION_LIMITS,
    SECTION_THRESHOLDS,
    SUBENTRY_ROOM,
    TITLE,
)
from .store import VentilationStore

CONF_NAME = "name"
# Form fields of the room's first step; the second step turns them into pairs and contacts.
CONF_HUMIDITY_SENSORS = "humidity_sensors"
CONF_KEEP_LEARNING = "keep_learning"
# The second step has one translated label per sensor and contact, so their number is limited.
MAX_PAIRS = 6
MAX_CONTACTS = 8


def _number(minimum: float, maximum: float, step: float, unit: str) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=step,
            unit_of_measurement=unit,
            mode=NumberSelectorMode.BOX,
        )
    )


def _own_entities(hass: HomeAssistant, entry: ConfigEntry | None) -> list[str]:
    """Return the integration's own entities: they are results, never sources."""
    if entry is None:
        return []
    registry = er.async_get(hass)
    return [e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)]


def _house_schema(options: Mapping[str, Any], own: list[str]) -> vol.Schema:
    thresholds = options.get(SECTION_THRESHOLDS, {})
    limits = options.get(SECTION_LIMITS, {})

    def suggested(key: str) -> dict[str, Any]:
        return {"suggested_value": options.get(key)}

    minutes = {
        vol.Optional(key, default=limits.get(key, default)): _number(3, 120, 1, "min")
        for key, default in DEFAULT_LIMITS.items()
    }
    return vol.Schema(
        {
            vol.Required(
                CONF_OUTDOOR_TEMPERATURE, description=suggested(CONF_OUTDOOR_TEMPERATURE)
            ): EntitySelector(
                EntitySelectorConfig(
                    domain="sensor", device_class="temperature", exclude_entities=own
                )
            ),
            vol.Required(
                CONF_OUTDOOR_HUMIDITY, description=suggested(CONF_OUTDOOR_HUMIDITY)
            ): EntitySelector(
                EntitySelectorConfig(domain="sensor", device_class="humidity", exclude_entities=own)
            ),
            vol.Required(SECTION_THRESHOLDS): section(
                vol.Schema(
                    {
                        vol.Optional(
                            CONF_RH_TRIGGER,
                            default=thresholds.get(CONF_RH_TRIGGER, DEFAULT_RH_TRIGGER),
                        ): _number(30, 90, 1, "%"),
                        vol.Optional(
                            CONF_RH_TARGET,
                            default=thresholds.get(CONF_RH_TARGET, DEFAULT_RH_TARGET),
                        ): _number(30, 90, 1, "%"),
                        vol.Optional(
                            CONF_DELTA_MIN,
                            default=thresholds.get(CONF_DELTA_MIN, DEFAULT_DELTA_MIN),
                        ): _number(0.5, 5, 0.1, "g/m³"),
                        vol.Optional(
                            CONF_DEW_MARGIN,
                            default=thresholds.get(CONF_DEW_MARGIN, DEFAULT_DEW_MARGIN),
                        ): _number(0.5, 5, 0.5, "K"),
                    }
                ),
                {"collapsed": True},
            ),
            vol.Required(SECTION_LIMITS): section(
                vol.Schema(
                    {
                        **minutes,
                        vol.Optional(
                            CONF_OPEN_THRESHOLD,
                            default=limits.get(CONF_OPEN_THRESHOLD, DEFAULT_OPEN_THRESHOLD),
                        ): _number(10, 30, 0.5, "°C"),
                        vol.Optional(
                            CONF_MAX_DROP, default=limits.get(CONF_MAX_DROP, DEFAULT_MAX_DROP)
                        ): _number(0.5, 5, 0.1, "K"),
                    }
                ),
                {"collapsed": True},
            ),
        }
    )


def _validate_house(user_input: Mapping[str, Any]) -> dict[str, str]:
    thresholds = user_input.get(SECTION_THRESHOLDS) or {}
    target = thresholds.get(CONF_RH_TARGET, DEFAULT_RH_TARGET)
    if target >= thresholds.get(CONF_RH_TRIGGER, DEFAULT_RH_TRIGGER):
        return {"base": "target_not_below_trigger"}
    return {}


class VentilationProConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-instance config flow: one house per Home Assistant."""

    VERSION = 1
    MINOR_VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the house settings; rooms are added afterwards as subentries."""
        errors = _validate_house(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_create_entry(title=TITLE, data={}, options=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_house_schema(user_input or {}, []), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(_config_entry: ConfigEntry) -> HouseOptionsFlow:
        """Return the options flow for the house settings."""
        return HouseOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls,
        config_entry: ConfigEntry,  # noqa: ARG003 – the same for every entry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Rooms are subentries."""
        return {SUBENTRY_ROOM: RoomSubentryFlow}


class HouseOptionsFlow(OptionsFlow):
    """Change the house settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and save the house settings."""
        errors = _validate_house(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_house_schema(
                user_input or self.config_entry.options,
                _own_entities(self.hass, self.config_entry),
            ),
            errors=errors,
        )


def _room_schema(current: Mapping[str, Any], own: list[str]) -> vol.Schema:
    def suggested(key: str) -> dict[str, Any]:
        return {"suggested_value": current.get(key)}

    return vol.Schema(
        {
            vol.Optional(CONF_NAME, description=suggested(CONF_NAME)): TextSelector(),
            vol.Required(
                CONF_HUMIDITY_SENSORS, description=suggested(CONF_HUMIDITY_SENSORS)
            ): EntitySelector(
                EntitySelectorConfig(
                    domain="sensor", device_class="humidity", multiple=True, exclude_entities=own
                )
            ),
            # Contacts are not narrowed by device class: many have none, and a contact that
            # cannot be picked is worse than a long list.
            vol.Optional(CONF_CONTACTS, default=list(current.get(CONF_CONTACTS, []))): (
                EntitySelector(
                    EntitySelectorConfig(
                        domain="binary_sensor", multiple=True, exclude_entities=own
                    )
                )
            ),
            vol.Optional(
                CONF_POSITION_CONTACT, description=suggested(CONF_POSITION_CONTACT)
            ): EntitySelector(EntitySelectorConfig(domain="sensor", exclude_entities=own)),
            vol.Optional(
                CONF_ROOM_TEMPERATURE, description=suggested(CONF_ROOM_TEMPERATURE)
            ): EntitySelector(
                EntitySelectorConfig(
                    filter=[
                        EntityWithDeviceFilterSelectorConfig(domain="climate"),
                        EntityWithDeviceFilterSelectorConfig(
                            domain="sensor", device_class="temperature"
                        ),
                    ],
                    exclude_entities=own,
                )
            ),
            vol.Optional(
                CONF_GLASS_FACTOR, default=current.get(CONF_GLASS_FACTOR, DEFAULT_GLASS_FACTOR)
            ): _number(0.4, 0.9, 0.05, ""),
            vol.Optional(
                CONF_GLASS_FACTOR_COVERED, description=suggested(CONF_GLASS_FACTOR_COVERED)
            ): _number(0.4, 0.95, 0.05, ""),
        }
    )


def _form_of(data: Mapping[str, Any], title: str) -> dict[str, Any]:
    """Return a stored room as the first step's form values."""
    return {
        CONF_NAME: title,
        CONF_HUMIDITY_SENSORS: [pair[CONF_HUMIDITY] for pair in data.get(CONF_PAIRS, [])],
        CONF_CONTACTS: [contact[CONF_ENTITY] for contact in data.get(CONF_CONTACTS, [])],
        CONF_POSITION_CONTACT: data.get(CONF_POSITION_CONTACT),
        CONF_ROOM_TEMPERATURE: data.get(CONF_ROOM_TEMPERATURE),
        CONF_GLASS_FACTOR: data.get(CONF_GLASS_FACTOR, DEFAULT_GLASS_FACTOR),
        CONF_GLASS_FACTOR_COVERED: data.get(CONF_GLASS_FACTOR_COVERED),
    }


async def async_forget_room(hass: HomeAssistant, entry: ConfigEntry, room_id: str) -> None:
    """Drop what a room learned, whether the entry is loaded or not."""
    if entry.state is ConfigEntryState.LOADED:
        await entry.runtime_data.rooms[room_id].async_forget()
        return
    store = VentilationStore(hass)
    try:
        await store.async_load(set(entry.subentries))
    except UnsupportedStorageVersionError:
        return  # written by a newer version: not ours to change, and the entry will not load
    await store.async_drop(room_id)


class RoomSubentryFlow(ConfigSubentryFlow):
    """Add or change a room: its sensors and contacts, then per sensor and contact the details."""

    def __init__(self) -> None:
        """Start without a room; the first step fills it in."""
        super().__init__()
        self._title = ""
        self._form: dict[str, Any] = {}
        self._data: dict[str, Any] = {}

    @property
    def _reconfiguring(self) -> bool:
        return self.source == "reconfigure"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a room."""
        return await self._async_room_step("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a room."""
        subentry = self._get_reconfigure_subentry()
        return await self._async_room_step(
            "reconfigure", user_input, _form_of(subentry.data, subentry.title)
        )

    async def _async_room_step(
        self, step_id: str, user_input: dict[str, Any] | None, current: Mapping[str, Any]
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_HUMIDITY_SENSORS):
                errors[CONF_HUMIDITY_SENSORS] = "no_humidity_sensor"
            elif len(user_input[CONF_HUMIDITY_SENSORS]) > MAX_PAIRS:
                errors[CONF_HUMIDITY_SENSORS] = "too_many_sensors"
            elif len(user_input.get(CONF_CONTACTS, [])) > MAX_CONTACTS:
                errors[CONF_CONTACTS] = "too_many_contacts"
            elif (user_input.get(CONF_GLASS_FACTOR_COVERED) or 1) < user_input.get(
                CONF_GLASS_FACTOR, DEFAULT_GLASS_FACTOR
            ):
                # A cover keeps the pane warmer, never colder.
                errors[CONF_GLASS_FACTOR_COVERED] = "covered_factor_below_factor"
            else:
                self._title = (user_input.get(CONF_NAME) or "").strip() or self._default_name(
                    user_input[CONF_HUMIDITY_SENSORS][0]
                )
                self._form = user_input
                return await self.async_step_details()
            current = user_input
        own = _own_entities(self.hass, self._get_entry())
        return self.async_show_form(
            step_id=step_id, data_schema=_room_schema(current, own), errors=errors
        )

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Per humidity sensor its temperature sensor, per contact whether it is a door."""
        humidity: list[str] = self._form[CONF_HUMIDITY_SENSORS]
        contacts: list[str] = self._form.get(CONF_CONTACTS, [])
        # Fields are temperature_1, door_1, …: fixed keys, so their labels can be translated
        # strings that show the sensor's or contact's name (placeholders) instead of an entity id.
        temperature_fields = {f"temperature_{i}": e for i, e in enumerate(humidity, start=1)}
        door_fields = {f"door_{i}": e for i, e in enumerate(contacts, start=1)}
        cover_fields = {f"cover_{i}": e for i, e in enumerate(contacts, start=1)}
        stored = self._get_reconfigure_subentry().data if self._reconfiguring else {}
        if user_input is not None:
            self._data = {
                CONF_PAIRS: [
                    {CONF_TEMPERATURE: user_input[key], CONF_HUMIDITY: entity_id}
                    for key, entity_id in temperature_fields.items()
                ],
                CONF_CONTACTS: [
                    {
                        CONF_ENTITY: entity_id,
                        CONF_DOOR: bool(user_input.get(door)),
                        # Stored only when there is one, like the other optional sources.
                        **({CONF_COVER: user_input[cover]} if user_input.get(cover) else {}),
                    }
                    for (door, entity_id), cover in zip(
                        door_fields.items(), cover_fields, strict=True
                    )
                ],
                CONF_GLASS_FACTOR: self._form.get(CONF_GLASS_FACTOR, DEFAULT_GLASS_FACTOR),
            }
            for key in (CONF_POSITION_CONTACT, CONF_ROOM_TEMPERATURE, CONF_GLASS_FACTOR_COVERED):
                if self._form.get(key):
                    self._data[key] = self._form[key]
            if self._reconfiguring and self._openings(self._data) != self._openings(stored):
                return await self.async_step_learning()
            return self._finish()
        known_pairs = {
            pair[CONF_HUMIDITY]: pair[CONF_TEMPERATURE] for pair in stored.get(CONF_PAIRS, [])
        }
        known_doors = {
            contact[CONF_ENTITY]: contact[CONF_DOOR] for contact in stored.get(CONF_CONTACTS, [])
        }
        known_covers = {
            contact[CONF_ENTITY]: contact.get(CONF_COVER)
            for contact in stored.get(CONF_CONTACTS, [])
        }
        schema: dict[Any, Any] = {}
        placeholders: dict[str, str] = {}
        own = _own_entities(self.hass, self._get_entry())
        for key, entity_id in temperature_fields.items():
            guess = known_pairs.get(entity_id) or self._temperature_of(entity_id)
            schema[vol.Required(key, description={"suggested_value": guess})] = EntitySelector(
                EntitySelectorConfig(
                    domain="sensor", device_class="temperature", exclude_entities=own
                )
            )
            placeholders[key] = self._name_of(entity_id)
        for (door, entity_id), cover in zip(door_fields.items(), cover_fields, strict=True):
            schema[vol.Optional(door, default=known_doors.get(entity_id, False))] = (
                BooleanSelector()
            )
            schema[
                vol.Optional(cover, description={"suggested_value": known_covers.get(entity_id)})
            ] = EntitySelector(EntitySelectorConfig(domain="cover"))
            placeholders[door] = placeholders[cover] = self._name_of(entity_id)
        return self.async_show_form(
            step_id="details",
            data_schema=vol.Schema(schema),
            description_placeholders=placeholders,
        )

    async def async_step_learning(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask whether to keep what the room learned, now that its contacts changed."""
        if user_input is not None:
            if not user_input[CONF_KEEP_LEARNING]:
                await async_forget_room(
                    self.hass, self._get_entry(), self._get_reconfigure_subentry().subentry_id
                )
            return self._finish()
        return self.async_show_form(
            step_id="learning",
            data_schema=vol.Schema(
                {vol.Required(CONF_KEEP_LEARNING, default=True): BooleanSelector()}
            ),
        )

    def _finish(self) -> SubentryFlowResult:
        if self._reconfiguring:
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=self._title,
                data=self._data,
            )
        return self.async_create_entry(title=self._title, data=self._data)

    @staticmethod
    def _openings(data: Mapping[str, Any]) -> set[str]:
        """Return what opens in a room: the airings it learned from came through these."""
        openings = {contact[CONF_ENTITY] for contact in data.get(CONF_CONTACTS, [])}
        if data.get(CONF_POSITION_CONTACT):
            openings.add(data[CONF_POSITION_CONTACT])
        return openings

    def _name_of(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    def _temperature_of(self, humidity: str) -> str | None:
        """Return the temperature sensor of the device a humidity sensor belongs to."""
        registry = er.async_get(self.hass)
        entity = registry.async_get(humidity)
        if entity is None or entity.device_id is None:
            return None
        for sibling in er.async_entries_for_device(registry, entity.device_id):
            if sibling.domain == "sensor" and (
                (sibling.device_class or sibling.original_device_class) == "temperature"
            ):
                return sibling.entity_id
        return None

    def _default_name(self, entity_id: str) -> str:
        """Name the room after the area of its first humidity sensor, else after the sensor."""
        entity = er.async_get(self.hass).async_get(entity_id)
        area_id = entity.area_id if entity else None
        if entity and area_id is None and entity.device_id:
            device = dr.async_get(self.hass).async_get(entity.device_id)
            area_id = device.area_id if device else None
        if area_id and (area := ar.async_get(self.hass).async_get_area(area_id)):
            return area.name
        return self._name_of(entity_id)
