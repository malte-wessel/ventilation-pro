"""Tests for setup, unload and entry migration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ventilation_pro.const import DOMAIN, TITLE
from tests.python.conftest import HOUSE_OPTIONS, Setup


async def test_setup_and_unload(hass: HomeAssistant, setup_house: Setup) -> None:
    """The entry loads, reloads and unloads cleanly."""
    entry = await setup_house()
    assert entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.kitchen_ventilation").state == "idle"  # type: ignore[union-attr]

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    unloaded = hass.config_entries.async_get_entry(entry.entry_id)
    assert unloaded is not None
    assert unloaded.state is ConfigEntryState.NOT_LOADED


async def test_a_house_without_rooms_loads(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, options=HOUSE_OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    count = hass.states.get("sensor.ventilation_rooms_to_ventilate")
    assert count is not None
    assert count.state == "0"


async def test_newer_entry_version_is_refused(hass: HomeAssistant) -> None:
    """An entry written by a newer version is not touched."""
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, options=HOUSE_OPTIONS, version=2)
    entry.add_to_hass(hass)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert entry.version == 2


async def test_older_minor_version_is_migrated(hass: HomeAssistant) -> None:
    """An entry from an older minor version is brought up to date."""
    entry = MockConfigEntry(
        domain=DOMAIN, title=TITLE, options=HOUSE_OPTIONS, version=1, minor_version=0
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.version, entry.minor_version) == (1, 1)


async def test_newer_minor_version_is_left_alone(hass: HomeAssistant) -> None:
    """An entry a later release wrote keeps its version: lowering it would migrate it twice."""
    entry = MockConfigEntry(
        domain=DOMAIN, title=TITLE, options=HOUSE_OPTIONS, version=1, minor_version=5
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (entry.version, entry.minor_version) == (1, 5)
