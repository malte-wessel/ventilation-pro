# Ventilation Pro documentation

Ventilation Pro tells you when a room needs airing and when its window can close again. It reads
the temperature and humidity sensors and window contacts you already have, compares each room's air
with the outdoor air, and learns from every airing how fast that room dries.

> **Status: pre-release.** Everything below works and is covered by tests; it has not yet run in a
> real house for long.

| Page | What you find there |
| --- | --- |
| [Installing and removing](installation.md) | Requirements, installing with HACS or by hand, updating, and what a removal cleans up. |
| [How it works](how-it-works.md) | When a room is due, what happens while a window is open, what a room learns and from which airings. |
| [Configuration](configuration.md) | House settings, adding and changing rooms, every field and its default. |
| [Entities](entities.md) | Every entity a room creates, its states and attributes, the actions, and how entity ids are formed. |
| [Dashboards](dashboards.md) | Card examples with Home Assistant's built-in cards, and a notification automation. |
| [Troubleshooting](troubleshooting.md) | Common surprises and how to find out what a room concluded. |
| [Development](development.md) | The dev container with its simulated house, tests, and how the code is organised. |

## What it does not do

No dashboard cards, no notifications, no voice announcements, no fans or covers, no forecasts, no
energy or cost estimates, no CO₂ or particle sensors, no cloud. It provides entities; dashboards
and automations are yours.
