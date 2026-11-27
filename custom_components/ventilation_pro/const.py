"""Constants for Ventilation Pro."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "ventilation_pro"
TITLE: Final = "Ventilation"
SUBENTRY_ROOM: Final = "room"

STORAGE_KEY: Final = DOMAIN
# Major: breaking shape changes; minor: additive ones. Both migrate in store.py.
STORAGE_VERSION: Final = 1
STORAGE_MINOR_VERSION: Final = 3
# The store is written this long after something a room keeps has changed – what it learned, a
# session that started or ended – and no more often.
SAVE_DELAY_SECONDS: Final = 30
# New samples of a running session only matter after a crash, so they can wait this long.
SAVE_DELAY_SAMPLES_SECONDS: Final = 300

# House settings (config entry options)
CONF_OUTDOOR_TEMPERATURE: Final = "outdoor_temperature"
CONF_OUTDOOR_HUMIDITY: Final = "outdoor_humidity"
SECTION_THRESHOLDS: Final = "thresholds"
CONF_RH_TRIGGER: Final = "rh_trigger"
CONF_RH_TARGET: Final = "rh_target"
CONF_DELTA_MIN: Final = "delta_min"
CONF_DEW_MARGIN: Final = "dew_margin"
SECTION_LIMITS: Final = "limits"
CONF_OPEN_THRESHOLD: Final = "open_threshold"
CONF_LIMIT_BELOW_0: Final = "below_0"
CONF_LIMIT_BELOW_5: Final = "below_5"
CONF_LIMIT_BELOW_10: Final = "below_10"
CONF_LIMIT_ABOVE_10: Final = "above_10"
CONF_MAX_DROP: Final = "max_drop"

DEFAULT_RH_TRIGGER: Final = 60.0
DEFAULT_RH_TARGET: Final = 55.0
DEFAULT_DELTA_MIN: Final = 1.5
DEFAULT_DEW_MARGIN: Final = 1.0
DEFAULT_OPEN_THRESHOLD: Final = 15.0
DEFAULT_LIMITS: Final = {
    CONF_LIMIT_BELOW_0: 6,
    CONF_LIMIT_BELOW_5: 8,
    CONF_LIMIT_BELOW_10: 12,
    CONF_LIMIT_ABOVE_10: 20,
}
DEFAULT_MAX_DROP: Final = 1.5

# Room settings (subentry data)
CONF_PAIRS: Final = "pairs"  # [{"temperature": entity id, "humidity": entity id}]
CONF_TEMPERATURE: Final = "temperature"
CONF_HUMIDITY: Final = "humidity"
CONF_CONTACTS: Final = "contacts"  # [{"entity": entity id, "door": bool}]
CONF_ENTITY: Final = "entity"
CONF_DOOR: Final = "door"
CONF_COVER: Final = "cover"
CONF_POSITION_CONTACT: Final = "position_contact"
CONF_ROOM_TEMPERATURE: Final = "room_temperature"
CONF_GLASS_FACTOR: Final = "glass_factor"
CONF_GLASS_FACTOR_COVERED: Final = "glass_factor_covered"

DEFAULT_GLASS_FACTOR: Final = 0.7

# How often a room looks again without a change of its inputs: for the countdown while a session
# runs, otherwise to notice that sensors went quiet.
TICK_SESSION: Final = timedelta(seconds=30)
TICK_IDLE: Final = timedelta(minutes=5)
# After a start, entities that are missing are not reported before this is over: the
# integrations they belong to may still be loading.
START_GRACE: Final = timedelta(minutes=5)
# A contact or cover that is unavailable stays as it was last known – for this long. After that
# a dead battery would otherwise keep a window open for ever.
UNAVAILABLE_GRACE: Final = timedelta(hours=1)
# How far back a new room learns from the recorder (its default keeps ten days).
HISTORY: Final = timedelta(days=10)
