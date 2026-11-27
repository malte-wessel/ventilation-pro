# Ventilation Pro

[![Validate](https://github.com/malte-wessel/ventilation-pro/actions/workflows/validate.yml/badge.svg)](https://github.com/malte-wessel/ventilation-pro/actions/workflows/validate.yml)
[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![License](https://img.shields.io/github/license/malte-wessel/ventilation-pro)](LICENSE)

Tells you, room by room, when to air and when to close the window again – in Home Assistant, from
the temperature and humidity sensors and window contacts you already have.

A fixed "air for ten minutes" is wrong for most rooms: two open windows dry a room five to ten
times faster than one tilted window, and part of the moisture comes back from the walls after
closing. Ventilation Pro measures instead. It watches how fast each room's air dries while a
window is open, learns that rate, and says "close" when the room has reached its target – or
when it would get too cold.

> **Status: pre-release.** Covered by tests, not yet proven in a real house for long.

## Features

- **Airing is due** when a room is humid *and* the outdoor air is drier – or when the dew point
  reaches the coldest window pane, before it fogs.
- **Close when dry, not after a timer.** The target accounts for the moisture that returns from
  walls and furniture after closing.
- **A limit by outdoor temperature**, shortened for rooms that cool fast.
- **Learns per room** how fast it exchanges air – per number of open windows, open or tilted,
  and behind a closed shutter – and tells tilted from open by how fast the air dries. A new room
  learns from the recorder's history on day one.
- **Ignores doors people walk through** and contacts that bounce.
- **Entities only.** One sensor per room with a handful of attributes, a condensation risk for
  automations, diagnostic sensors. No cards, no notifications, no cloud.

## Documentation

| | |
| --- | --- |
| [Installing and removing](docs/installation.md) | Requirements, HACS, what a removal cleans up |
| [How it works](docs/how-it-works.md) | When a room is due, when it says close, what it learns |
| [Configuration](docs/configuration.md) | House settings and rooms, field by field |
| [Entities](docs/entities.md) | What each room creates, states, attributes, actions |
| [Dashboards](docs/dashboards.md) | Examples with built-in cards, and a notification |
| [Troubleshooting](docs/troubleshooting.md) | Common surprises, debug logging |
| [Development](docs/development.md) | Dev container with a simulated house, tests, code layout |

## Quick start

1. Requirements: Home Assistant 2026.10+, an outdoor temperature and humidity sensor, and per room
   a temperature and humidity sensor. Window contacts are optional but needed for "close".
2. HACS → Custom repositories → `https://github.com/malte-wessel/ventilation-pro` (Integration) →
   download **Ventilation Pro** → restart.
3. Settings → Devices & services → Add integration → *Ventilation Pro*: pick the outdoor sensors.
4. **Add room** for each room: its humidity sensors and its window and door contacts.

## Development

```sh
uv sync            # Python venv with Home Assistant and the test harness
scripts/check.sh   # everything CI runs: ruff, mypy, pytest
scripts/ha.sh      # a real Home Assistant with the simulated Dev House: http://localhost:8124, dev / dev
```

See [Development](docs/development.md), [AGENTS.md](AGENTS.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT
