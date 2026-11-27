# Development

## Set up

```sh
uv sync            # Python 3.14 venv with Home Assistant and its test harness
scripts/check.sh   # what CI runs: ruff, ruff format --check, mypy, pytest
scripts/check.sh --fix   # format and autofix first
```

The definition of done is a green `scripts/check.sh` plus a line in `CHANGELOG.md`.
[AGENTS.md](../AGENTS.md) lists the rules that are not obvious from the code.

## Code layout

| Path | What it does |
| --- | --- |
| `custom_components/ventilation_pro/engine/` | **The ventilation logic as pure Python** (no Home Assistant imports, explicit `now`). |
| `engine/psychro.py` | Absolute humidity, dew point, pane temperature. |
| `engine/model.py` | Settings, inputs, what a room learned, its session, what it concludes; the timing constants. |
| `engine/room.py` | `step(config, state, inputs, now)`: measure the air, follow the session, evaluate the room. |
| `engine/session.py` | Sessions: what counts as an airing, where it starts and ends, the samples it collects. |
| `engine/learn.py` | What a finished airing teaches: rates per opening, rebound, cooling. |
| `engine/replay.py` | Sources by key, and running recorded events through `step`. |
| `controller.py` | One room in Home Assistant: reads states, runs the engine, stores what changed, ticks. |
| `history.py`, `values.py` | Recorder history as engine events; reading numbers and contacts from states. |
| `store.py` | Persistence with versioned migrations. |
| `config_flow.py` | House settings, options, the room subentry flow. |
| `sensor.py`, `binary_sensor.py`, `entity.py` | Entities; they only read the controller. |
| `services.py` | The actions on what rooms learned. |
| `issues.py` | Repair issues for entities a room or the house uses that are gone. |
| `diagnostics.py` | The diagnostics download: settings, stored state and last evaluation per room. |

The rule of thumb: **behaviour goes into the engine**, the Home Assistant side only feeds it and
publishes its results. Engine tests run without Home Assistant and are fast; they are the place
for every new rule.

## Tests

| Folder / file | Covers |
| --- | --- |
| `tests/python/engine/` (must cover every branch of `engine/`; `scripts/check.sh` fails otherwise) | Physics, the state machine, sessions, learning, replay. `support.py` drives a room minute by minute. |
| `tests/python/test_config_flow.py` | House form, options, adding and changing rooms, keeping or dropping what a room learned. |
| `tests/python/test_room.py` | Rooms in a real Home Assistant core: states and attributes as air, windows and time change; failing sensors; entity names. |
| `tests/python/test_history.py` | Learning from a real recorder. |
| `tests/python/test_services.py` | The actions. |
| `tests/python/test_issues.py` | Repair issues for sources that are gone, and that unavailable or late ones are not. |
| `tests/python/test_store.py`, `tests/fixtures/storage/` | Stored rooms load into the current shape; older versions migrate. |
| `tests/python/test_diagnostics.py` | The diagnostics download. |
| `tests/python/test_lifecycle.py` | Removing a room or the integration leaves nothing behind; learning and a running airing survive a restart; a newer store is refused. |

Tests set sensor states by hand (`tests/python/conftest.py`: `set_air`, `set_outdoor`,
`set_contact`). Time moves with `freezer` and `async_fire_time_changed`.

## The dev Home Assistant and the Dev House

```sh
scripts/ha.sh          # start (or restart) http://localhost:8124, user dev / dev
scripts/ha.sh stop     # stop gracefully and remove the container
scripts/ha.sh reset    # remove the container and its config volume
```

It runs the official Home Assistant image (version and port in `test/ha/.env`) with the
integration mounted from your working copy; restart it after Python changes.
`scripts/ha-setup.mjs` finishes onboarding, adds the integration, the Dev House rooms that are
missing and the *Dev House* dashboard. It never changes or removes a room you set up yourself.
`VENTILATION_SETUP_ENTRY=0 scripts/ha.sh` leaves adding the integration and its rooms to you, to
try the setup in the UI (after `scripts/ha.sh reset` for a fresh start).

The **Dev House** (`test/ha/custom_components/dev_house`, mounted only into the dev instance) is a
fictional house to try the integration without hardware: seven rooms with battery sensors that
lag behind the air and report temperature and humidity at different moments, window and door
contacts, shutters in front of some windows, a bathroom window handle that knows *tilted*, a
front door people walk through, and an outdoor station. Its model of the air has an exchange rate per opening (open, tilted, two windows
as a draught), a reservoir that gives moisture back after an airing, moisture sources, and a
temperature that falls while a window is open. Some rooms start humid enough to be due.

Actions of the Dev House (Developer tools → Actions):

| Action | Simulates |
| --- | --- |
| `dev_house.set_window` | Close, tilt or open contacts; without a position they toggle (the dashboard tiles do that on tap). |
| `dev_house.set_cover` | Move a shutter (0 closed, 100 open); the cover entities also take the usual cover actions. |
| `dev_house.set_outdoor` | Change the outdoor temperature and humidity. |
| `dev_house.add_moisture` | A shower or cooking: water into a room's air at once. |
| `dev_house.drop_sensor` | Sensors unavailable for a while. |

Options in `test/ha/configuration.yaml`: `speed` makes the air change faster than real time (keep
1 to judge countdowns, which run in real minutes); `door_traffic: false` stops the front door.

## Privacy

The repository is public. Never commit anything from a real installation – names, entity ids,
places, measurements, coordinates, diagnostics or history. Fixtures are synthetic; the dev
instance uses the Dev House.

## Releasing

Versions in `manifest.json` and `pyproject.toml` must agree; a tag `vX.Y.Z` (or `vX.Y.Z-beta.N` for a
pre-release) starts the release workflow, which checks the versions and publishes a GitHub release
that HACS offers.
