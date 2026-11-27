"""Constants for Dev House."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "dev_house"
CONF_SPEED: Final = "speed"  # how much faster than real time the air changes
CONF_DOOR_TRAFFIC: Final = "door_traffic"  # whether people walk through the front door
TICK: Final = timedelta(seconds=5)
