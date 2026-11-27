# Ventilation Pro – guide for coding agents

A Home Assistant custom integration (HACS category _integration_) that tells, room by room, when
airing is due and when the window can close again, and learns how fast each room exchanges air.
Entities only: no cards, no notifications, no actuators. Python only. Read this file first;
`docs/how-it-works.md` describes the behaviour.

## Map

| Path | What it is |
| --- | --- |
| `custom_components/ventilation_pro/` | The integration. `manifest.json` carries the version. |
| `custom_components/ventilation_pro/engine/` | **The ventilation logic as pure Python**: moist-air physics, the room's state machine, sessions, learning, history replay. No `homeassistant` imports. |
| `custom_components/ventilation_pro/strings.json` | Backend strings (config flow, entities, services); `translations/{en,de}.json` are the shipped copies. |
| `tests/python/` | pytest with `pytest-homeassistant-custom-component`: a real HA core, no browser. `tests/python/engine/` tests the engine without HA. |
| `tests/fixtures/` | Storage fixtures (synthetic) for the store migration tests: one per stored shape. |
| `scripts/check.sh` | Definition of done: ruff, format check, mypy, pytest, engine branch coverage. `--fix` formats first. |
| `test/ha/custom_components/dev_house/` | The Dev House: a fictional house with simulated rooms, battery sensors, windows, a door and an outdoor station, mounted only into the dev HA. |
| `test/ha/`, `scripts/ha.sh`, `scripts/ha-setup.mjs` | A real Home Assistant (official image, `HA_VERSION` in `test/ha/.env`) with the integration mounted. `scripts/ha.sh reset` wipes its config volume. |

## Rules that are not obvious from the code

1. **Decisions live in the engine.** `engine/` decides what a room recommends and what it learns;
   the Home Assistant side (`controller.py`, entities) only collects inputs, calls `engine.room.step`
   and publishes the result. Never decide in an entity or a listener. The engine takes an explicit
   `now` (aware UTC); it never reads the clock.
2. **Live and replay run the same code.** `engine.replay.replay` feeds recorded events through the
   same `step` as live. A rule added to one applies to the other; never special-case the replay.
3. **Attributes are few on purpose.** Every attribute change writes a recorder row. Measurements are
   separate diagnostic sensors, not attributes of the main sensor.
4. **State that must survive restarts lives in the Store** (`store.py`), keyed by subentry id, not in
   RestoreEntity: what a room learned and its open session. Changing a stored shape: additive → bump
   `STORAGE_MINOR_VERSION` and fill the keys in `_async_migrate_func`; breaking → bump
   `STORAGE_VERSION` and convert. Add a fixture under `tests/fixtures/storage/` and a load test.
5. **Strings go through `strings.json`** and the translation files (en is the source, de second).
   Log messages and config errors stay English.
6. **Python style is ruff `ALL`** with the ignores in `pyproject.toml` (HA style: runtime imports, no
   copyright headers) and mypy strict. Every module starts with a one-line docstring.
7. **Tests describe behaviour.** Engine tests drive a room minute by minute
   (`tests/python/engine/support.py`) and assert on what it recommends and learns. HA tests drive the
   real config entry (`MockConfigEntry`, `hass.config_entries.async_setup`) and assert on HA state.
   Time moves with `freezer` + `async_fire_time_changed`.
8. **Schemas use probatio** (`import probatio as vol`), Home Assistant's validation library since
   2026.10.
9. **Minimum HA is 2026.10** (`hacs.json`). Dev HA (`test/ha/.env`) and pytest
   (`pytest-homeassistant-custom-component`) run the same version. Before using an HA API, check it
   exists in 2026.10 or raise the minimum with a changelog note.
10. **Versions agree**: `manifest.json` and `pyproject.toml`; the release workflow checks the tag
    against both. A tag with `-beta.N` becomes a pre-release in HACS.

## Definition of done

```sh
scripts/check.sh   # ruff check + ruff format --check + mypy + pytest + engine branch coverage 100 %
```

Then add a line to `CHANGELOG.md` under the next version and update the docs that describe the change.

## Conventions

- **The repository is public.** Never commit anything from a real installation: names of people,
  rooms or places, entity ids, device names or serials, schedules, coordinates, measurements, raw
  diagnostics or history. Fixtures are synthetic; the dev HA uses the fictional Dev House.
- English for docs, comments, names, keys and states, and commit messages. Commit messages:
  imperative subject, body explains why.
- Inside the engine temperatures are °C, humidity is % RH, absolute humidity and excess are g/m³
  and rates are per minute at 20 K. The Home Assistant side converts: °F and K on the way in
  (`values.number_of`), per hour on the entities.
- A state that depends on a threshold is held with a band (`engine/model.py`), so a value resting
  on the threshold does not flip it. A new threshold gets one too.
- Times are aware datetimes in UTC inside the engine and the store (ISO strings in storage).
- Entity unique ids are `<subentry_id>_<key>`; one device per room with identifier
  `(DOMAIN, subentry_id)`.
- Removing the integration deletes the store; removing a room drops its part of the store.
