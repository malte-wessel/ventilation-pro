# Entities

Each room is a device. In an area the device is called *Ventilation* and Home Assistant puts the
area in front: `sensor.kitchen_ventilation`. A room whose sensors are in no area is called
*‹name› Ventilation*. The examples below use a room in the area *Kitchen*.

## Per room

### `sensor.kitchen_ventilation` – the recommendation

| State | Meaning |
| --- | --- |
| `idle` | No airing needed (or the room was aired in the last 30 minutes). |
| `due` | Airing recommended. |
| `airing` | A window is open; keep it open. |
| `close` | Close the window: the target or the limit is reached. |
| `open` | A window is open and it is mild outside: no countdown. |

| Attribute | Values | Meaning |
| --- | --- | --- |
| `minutes` | number or none | Recommended airing with the windows wide open, while the windows are closed and airing would help. |
| `remaining_minutes` | number or none | While airing; `0` in `close`; none otherwise. |
| `reason` | `humidity`, `condensation`, `none` | Why the room needs airing. |
| `severity` | `ok`, `elevated`, `high` | How bad the air is, for colours. |
| `waiting_for` | `target`, `limit`, `min_time`, none | What ends the running airing. |
| `target` | g/m³ or none | The absolute humidity the airing aims for. |
| `opening` | `open`, `tilted`, `unknown` | How far the windows are open, as far as known. |

Attributes are few on purpose: every attribute change writes a recorder row. Measurements are
sensors of their own.

### `binary_sensor.kitchen_ventilation_condensation_risk`

On while the room's dew point has reached its coldest pane. Use it in automations.

### Diagnostic sensors

All but the dew point start disabled; enable what you need on the device page.

| Entity | Unit | Meaning |
| --- | --- | --- |
| `sensor.kitchen_ventilation_dew_point` | °C | Dew point of the wettest spot. |
| `sensor.kitchen_ventilation_glass_temperature` | °C | Estimated temperature of the coldest pane. |
| `sensor.kitchen_ventilation_absolute_humidity` | g/m³ | Water in the room's air. |
| `sensor.kitchen_ventilation_moisture_excess` | g/m³ | Room minus outdoor. |
| `sensor.kitchen_ventilation_air_exchange_rate` | 1/h | Learned air changes per hour with the windows open, at 20 K between room and outdoors. |
| `sensor.kitchen_ventilation_last_airing` | time | When the last airing ended. |

Attributes of the **air exchange rate**:

| Attribute | Meaning |
| --- | --- |
| `open_rate`, `tilted_rate` | The two rates per hour. One that is not learned yet follows the other by a factor of six. |
| `open_sessions`, `tilted_sessions` | How many airings each rate is based on. |
| `days` | Days with at least one airing that taught something. |
| `learned` | `false` while the room still uses the starting values. |
| `rebound` | Share of the removed moisture that comes back after closing. |
| `temperature_drop` | Kelvin per hour the room cools per kelvin of difference to outdoors. |

Attributes of the **last airing**: `duration` (minutes), `start_excess`, `end_excess` (g/m³),
`rate` (per hour at 20 K; none if the airing taught nothing) and `opening`.

## For the house

`sensor.ventilation_rooms_to_ventilate` – how many rooms are `due`, with the attribute `rooms`
listing their names.

## Actions

| Action | What it does |
| --- | --- |
| `ventilation_pro.reset_learning` | Forgets what rooms learned; they start from the defaults. |
| `ventilation_pro.relearn_from_history` | Replaces what rooms learned by what the recorder's last ten days teach. |

Both take `device_id`: one or more room devices. Without it they apply to all rooms.

## Names in other languages

Entity ids follow Home Assistant's language at the time a room is added. In German the device is
*Lüften*, so the same room gets `sensor.kitchen_luften`, `sensor.kitchen_luften_taupunkt` and
`binary_sensor.kitchen_luften_kondensationsrisiko`. States and attribute values are always the
English keys above; the UI translates them.
