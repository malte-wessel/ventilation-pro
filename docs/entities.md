# Entities

Each room is a device. A room named like the area of its sensors is called *Ventilation*, and
Home Assistant puts the area in front: `sensor.kitchen_ventilation`. A room with another name, or
without an area, is called *‹name› Ventilation*. The examples below use a room named *Kitchen*
in the area *Kitchen*.

## Per room

### `sensor.kitchen_ventilation` – the recommendation

| State | Meaning |
| --- | --- |
| `idle` | No airing needed (or the room was aired in the last 30 minutes). |
| `due` | Airing recommended. |
| `airing` | A window is open in a room that needed airing; keep it open. |
| `close` | Close the window: the target or the limit is reached. |
| `open` | A window is open and there is nothing to count down: it is mild outside, or the room needed no airing. |

| Attribute | Values | Meaning |
| --- | --- | --- |
| `minutes` | number or none | Recommended airing with the windows wide open, while the windows are closed and airing would help. |
| `remaining_minutes` | number or none | While airing; `0` in `close`; none otherwise. |
| `reason` | `humidity`, `condensation`, `none` | Why the room needs airing. |
| `severity` | `ok`, `elevated`, `high` | How bad the air is, for colours. |
| `waiting_for` | `target`, `limit`, `min_time`, none | What ends the running airing. |
| `target` | g/m³ or none | The absolute humidity the airing aims for. |
| `opening` | `open`, `tilted`, `covered`, `unknown` | How the windows are open, as far as known. `covered`: every open window sits behind a closed cover. |

Attributes are few on purpose: every attribute change writes a recorder row. Measurements are
sensors of their own.

### `binary_sensor.kitchen_ventilation_condensation_risk`

On while the room's dew point has reached its coldest pane. Use it in automations.

### Diagnostic sensors

The ones that explain a recommendation are on from the start. The last three start disabled;
enable them on the device page if you want them.

| Entity | Unit | Meaning |
| --- | --- | --- |
| `sensor.kitchen_ventilation_humidity` | % | The highest relative humidity of the room's sensors: what the trigger compares. |
| `sensor.kitchen_ventilation_absolute_humidity` | g/m³ | Water in the room's air, at the wettest spot. |
| `sensor.kitchen_ventilation_moisture_excess` | g/m³ | Room minus outdoor. |
| `sensor.kitchen_ventilation_dew_point` | °C | Dew point of the wettest spot. |
| `sensor.kitchen_ventilation_glass_temperature` | °C | Estimated temperature of the coldest pane. *Disabled.* |
| `sensor.kitchen_ventilation_air_exchange_rate` | 1/h | Learned air changes per hour with every window open, at 20 K between room and outdoors. *Disabled.* |
| `sensor.kitchen_ventilation_last_airing` | time | When the last airing ended. *Disabled.* |

Attributes of the **air exchange rate**:

| Attribute | Meaning |
| --- | --- |
| `windows` | How many windows "every window open" means for this room. |
| `open_rate`, `tilted_rate`, `covered_rate` | The rates per hour for that many windows, by how they are open. One that is not learned yet follows a learned one. |
| `sessions` | How many airings taught the room a rate. |
| `days` | Days with at least one such airing. |
| `learned` | `false` while the room still uses the starting values. |
| `rebound` | Share of the removed moisture that comes back after closing. |
| `temperature_drop` | Kelvin per hour the room cools per kelvin of difference to outdoors. |

Attributes of the **last airing**: `duration` (minutes), `start_excess`, `end_excess` (g/m³),
`rate` (per hour at 20 K; none if the airing taught nothing), `opening` and `windows`.

Entities write a new state only when what they show changes.

## For the house

- `sensor.ventilation_rooms_to_ventilate` – how many rooms are `due`, with the attribute `rooms`
  listing their names.
- `sensor.ventilation_outdoor_absolute_humidity` – the water in the outdoor air in g/m³, what
  every room is compared with. Plot it against a room's absolute humidity.

## Actions

| Action | What it does |
| --- | --- |
| `ventilation_pro.reset_learning` | Forgets what rooms learned; they start from the defaults. |
| `ventilation_pro.relearn_from_history` | Replaces what rooms learned by what the recorder's last ten days teach. |

Both take `device_id`: one or more room devices. Without it they apply to all rooms. Relearning
keeps what a room knows if its history holds no airing that counts.

## Diagnostics

Settings → Devices & services → Ventilation Pro → ⋮ → **Download diagnostics** gives a file with
the house settings and, per room, its settings, what it has learned, its running airing and its
last evaluation. Nothing is sent anywhere. The file holds entity ids and room names.

## Names in other languages

Entity ids follow Home Assistant's language at the time a room is added. In German the device is
*Lüften*, so the same room gets `sensor.kitchen_luften`, `sensor.kitchen_luften_taupunkt` and
`binary_sensor.kitchen_luften_kondensationsrisiko`. States and attribute values are always the
English keys above; the UI translates them.
