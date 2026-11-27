"""Repair issues for entities the house or a room uses that are gone."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.event import async_call_later

from .const import CONF_OUTDOOR_HUMIDITY, CONF_OUTDOOR_TEMPERATURE, DOMAIN, START_GRACE
from .controller import RoomController

ISSUE_OUTDOOR = "outdoor_sources_missing"
ISSUE_ROOM = "room_sources_missing"


def entity_missing(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether an entity is gone: no state and not registered, or disabled.

    A renamed or deleted entity looks like this; an unavailable one does not, and neither does
    one whose integration has not set it up yet.
    """
    if hass.states.get(entity_id) is not None:
        return False
    entry = er.async_get(hass).async_get(entity_id)
    return entry is None or entry.disabled_by is not None


class SourceWatch:
    """Looks after every evaluation whether the sources still exist, and says which do not.

    Without it a renamed sensor just makes rooms unavailable, with no hint why.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        rooms: Iterable[RoomController],
        *,
        at_once: bool,
    ) -> None:
        """Start with nothing reported; `at_once` skips the wait for other integrations."""
        self.hass = hass
        self._at_once = at_once
        self._outdoor = (
            entry.options[CONF_OUTDOOR_TEMPERATURE],
            entry.options[CONF_OUTDOOR_HUMIDITY],
        )
        self._rooms = list(rooms)
        self._raised: dict[str, list[str]] = {}
        self._unsubs: list[CALLBACK_TYPE] = []

    @callback
    def async_start(self) -> None:
        """Look once other integrations had time to load, then after every evaluation."""
        if self._at_once:
            self._watch()
        else:
            self._unsubs.append(async_call_later(self.hass, START_GRACE, self._on_grace_over))

    @callback
    def async_stop(self) -> None:
        """Stop looking; drop the issues (unload, reload, removal)."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for issue_id in self._raised:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        self._raised.clear()

    @callback
    def _on_grace_over(self, _now: datetime) -> None:
        self._watch()

    def _watch(self) -> None:
        # A removed or renamed entity loses its state, which makes its room evaluate.
        self._unsubs.extend(room.add_listener(self._check) for room in self._rooms)
        self._check()

    @callback
    def _check(self) -> None:
        self._report(ISSUE_OUTDOOR, ISSUE_OUTDOOR, self._outdoor, {})
        for room in self._rooms:
            # The outdoor sensors feed every room; they are the house's to report.
            own = [source for source in room.sources if source not in self._outdoor]
            self._report(f"{ISSUE_ROOM}_{room.room_id}", ISSUE_ROOM, own, {"room": room.name})

    def _report(
        self, issue_id: str, key: str, sources: Iterable[str], placeholders: dict[str, str]
    ) -> None:
        missing = [source for source in sources if entity_missing(self.hass, source)]
        if missing == self._raised.get(issue_id, []):
            return
        if not missing:
            del self._raised[issue_id]
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        self._raised[issue_id] = missing
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={**placeholders, "entities": ", ".join(missing)},
        )
