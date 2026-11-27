# Configuration

Everything is set up in the UI: Settings → Devices & services → **Ventilation Pro**.

## House settings

Asked once when you add the integration; change them later with **Configure**.

| Field | Default | What it does |
| --- | --- | --- |
| Outdoor temperature | – | A sensor in the shade. Airing limits and the pane temperature depend on it. |
| Outdoor humidity | – | Relative humidity outdoors. Together with the temperature it gives the water in the outdoor air. |

**Thresholds**

| Field | Default | What it does |
| --- | --- | --- |
| Airing due from | 60 % | Relative humidity from which a room is due. |
| Aired enough at | 55 % | Relative humidity an airing aims for. Must be below the trigger. |
| Minimum moisture excess | 1.5 g/m³ | A room is only due while its air holds at least this much more water than the outdoor air. |
| Dew point margin | 1 K | An airing also aims to get the dew point this far below the coldest pane. At least 0.5 K. |

**Longest airing**

| Field | Default | What it does |
| --- | --- | --- |
| Below 0 °C | 6 min | Longest airing at that outdoor temperature. |
| Below 5 °C | 8 min | |
| Below 10 °C | 12 min | |
| From 10 °C | 20 min | |
| No countdown from | 15 °C | From this outdoor temperature an open window is just "open". |
| Tolerated cooling | 1.5 K | A room that learned how fast it cools ends an airing before it loses more. |

## Rooms

**Add room** on the integration page. A room is whatever shares air: usually one room, sometimes
an open-plan floor.

### Step 1: the room

| Field | Default | What it does |
| --- | --- | --- |
| Name | The area of the first humidity sensor | The room's name. |
| Humidity sensors | – | One to six. The wettest spot decides. |
| Windows and doors | none | Up to eight contact sensors of everything that airs the room. Without any, the room only says when airing is due. |
| Contact that knows tilted | none | A sensor with the states `closed`, `tilted` and `open`, such as a window handle. It counts as a window of its own: do not also list that window's contact. What it says applies to the room, so it suits rooms where it is the only window. Without one, tilted and open are told apart by how fast the air dries. |
| Room temperature | The mean of the sensors | A thermostat (its current temperature) or a temperature sensor that represents the room. |
| Glass factor | 0.7 | How warm the coldest pane is between outdoor (0) and room temperature (1). See below. |
| Glass factor with covers closed | none | Optional, and not below the glass factor. Applies while every cover of the room's windows (next step) is closed: a shutter keeps the pane warmer. Empty: covers do not matter for the pane. |

### Step 2: sensors and contacts

- **For each humidity sensor: its temperature sensor.** Humidity only means something together
  with the temperature at the same spot, so pick the sensor of the same device. It is suggested
  when the device has one.
- **For each contact: is it a door?** Mark doors people walk through. A door counts as an airing
  only after five minutes open.
- **For each contact: the cover in front of it**, if it has a shutter or blind. An open window
  behind a closed cover airs far more slowly; the room then learns that as a rate of its own
  instead of mistaking it for a tilted window. A cover counts as closed up to 20 % open.

Temperature sensors may report in °C, °F or K. Sensors are offered by their device class: a
template sensor needs `device_class: humidity` or `temperature` to show up.

### Choosing the glass factor

| Glazing | Factor |
| --- | --- |
| Triple glazing | 0.8 |
| Double glazing | 0.7 |
| Roof windows, older double glazing | 0.55 – 0.65 |
| Single glazing | 0.45 |

If the room's windows have shutters that are down at night, the panes stay warmer then. A
second factor about 0.05 to 0.1 higher is a starting point for "with covers closed".

Tune both by observation on a cold morning:

- a pane fogs but the room did not warn → lower the factor by 0.05,
- the room warns but the panes stay dry → raise it.

### Changing a room

**⋮ → Change room** on the room. What the room learned is kept. If you change its windows and
doors, the form asks whether to keep it: the rates were learned with the old ones. Adding or
removing a cover does not ask.

### Names

A room named like the area of its first humidity sensor gets the device *Ventilation* in that
area (`sensor.kitchen_ventilation`). Any other name becomes part of the device's name
(*Dining Ventilation*), so two rooms can share an area.

### Removing a room

Removes its device, its entities and what it learned.
