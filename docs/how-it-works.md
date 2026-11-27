# How it works

## The idea

Relative humidity says how close air is to saturation at its temperature. To know whether opening
a window helps, compare the *water* in the air instead: **absolute humidity**, in grams per cubic
metre. Cold outdoor air at 85 % holds far less water than room air at 55 %.

For every room the integration computes

- the room's absolute humidity, from the wettest of its temperature and humidity sensor pairs,
- the outdoor absolute humidity,
- the **excess**: room minus outdoor. Airing can remove the excess, never more.

## When airing is due

A room is `due` when its windows are closed and

1. the excess is at least the *minimum moisture excess* (1.5 g/m³) – otherwise airing does not
   help, however humid the room is – and
2. the highest relative humidity of its sensors is at or above the trigger (60 %), **or** there
   is a condensation risk.

Each of these thresholds is **held**: a room that became humid at 60 % stays humid until it is
back below 58 % (or at its target), so a value resting on a threshold does not flip the state
with every report. The same goes for the excess (0.2 g/m³), the dew point at the pane (0.5 K)
and the outdoor temperature that decides whether an open window counts down (1 K).

### Condensation risk

The coldest surface in a room is usually a window pane. Its temperature is estimated as

```
glass = outdoor + glass factor × (room − outdoor)
```

The glass factor is 0.7 for ordinary double glazing and lower for roof windows and old panes;
you set it per room. When the room's dew point reaches the glass temperature, the pane fogs. The
room is then due even below the humidity trigger, and the *condensation risk* sensor turns on.

A closed shutter or blind keeps the pane warmer. If you give a room's windows their covers and
a second glass factor, that one applies while all of the room's covers are closed.

The `severity` attribute is `elevated` at the humidity trigger or with the dew point at the pane,
and `high` from 70 % or with the dew point 2 K above the pane.

## While a window is open

A window opened in a room that needs no airing is simply `open`: no countdown, no `close`. That
is every room that would not be `due` with its windows closed – dry enough, or humid but with
outdoor air too wet to help. The integration then has nothing to say about that window: not
when the room is dry, and not when the open window makes a humid room no drier. Reminding you
of a window left open in winter is a matter for whatever controls your heating.

If the room had a reason to be aired – it was due, or it is in the half hour after an airing and
still humid – and it is below the *no countdown* temperature (15 °C outdoors), the open window
is an **airing**:

| State | Meaning |
| --- | --- |
| `airing` | Keep the window open. `remaining_minutes` counts down. |
| `close` | The room reached its target, or the limit is up. It stays `close` until the window is closed. |

What ends an airing is in `waiting_for`:

- **`target`** – the room is dry enough: its highest relative humidity would read the target
  (55 %), and its dew point lies 1 K below the pane.

  Both are set for the air **as it was before the window opened, where it was measured**. The
  air cools while airing and warms up again afterwards; and a sensor on a cold wall reads a
  higher relative humidity than the same air does in the middle of the room, so the target is
  set for that sensor, not for the room's temperature. Part of the removed moisture comes back
  from walls and furniture after closing (see [Rebound](#rebound)), so the airing aims below the
  target by that share of what it removes.
- **`limit`** – the longest airing for the outdoor temperature: 6 minutes below 0 °C, 8 below
  5 °C, 12 below 10 °C, 20 above. A room that has learned how fast it cools shortens this limit so
  it does not lose more than the tolerated 1.5 K – to half the table's value at most, and it
  never lengthens it. The limit also applies when the target cannot be reached because the
  outdoor air is too humid for it, as long as the outdoor air is still the drier one.
- **`min_time`** – an airing is never shorter than 3 minutes, even if the room is dry sooner.

If the outdoor air holds as much water as the room's, or more, there is nothing to gain: the
room says `close` after the three minutes, whatever the limit.

From 15 °C outdoors an open window is `open` as well, whatever the room's air.

A room that turns humid while its window is already open – a shower with the bathroom window
open – becomes an airing at that moment. Its minutes count from then, and what it has to remove
is counted from the wettest air since. A single humid reading does not make an airing: if the
next report shows no reason any more, the window is just open again. Otherwise, once a session
has been an airing it stays one: it ends with `close`, not by dropping back to `open`.

### The room is judged as if it were still warm

A sensor near an open window cools within minutes. The same water then reads as a higher
relative humidity, and a thermostat under the window makes the pane look colder than it is. So
while a window is open, the room is judged as its air would read at the temperature from before
the window opened: for whether it is humid, for the condensation risk, and for the target. The
room's humidity and dew point sensors keep showing what is measured.

### After closing

For 30 minutes after an airing the room does not ask for the next one, even if it is still humid.
Moisture returns from the walls first, and the room should warm up again. The state is `idle`;
`reason` and `minutes` still say what the room would need.

## What counts as an airing

A session starts when a contact opens and ends 2 minutes after the last one closed. The two
minutes are there because sensors report the air late: the lowest humidity usually arrives a
minute or two after the window is shut.

- **Shorter than 60 seconds** in total: ignored – someone looked out, or a contact bounced.
- **A contact that closes and opens again within 2 minutes** continues the session.
- **Doors** (contacts you mark as a door) count only after 5 minutes open. Until then the room
  behaves as if nothing was open, so walking through a front door changes nothing.
- **An airing starts where it starts.** A window opened after someone walked through a door, or
  next to a door that has not been open long, begins a new airing; the countdown and the learned
  rate do not include the door.
- **A contact that becomes unavailable** says nothing: the window stays as it was last known,
  for up to an hour. After that, and for a contact that no longer exists, it counts as closed.

## What a room learns

### Air exchange rate

While a window is open, the excess decays roughly exponentially. From a finished airing the room
computes the rate of that decay and normalises it to 20 K between room and outdoors: warm air
escapes faster the colder it is outside (stack effect, with the square root of the temperature
difference).

Short airings compare the excess at the start with the lowest value seen until two minutes after
closing. Airings of 15 minutes and more with at least five samples are fitted through all samples.

A room keeps its rates apart by **what was open**:

- **How many windows.** One window and two windows across the room are different airings, so
  each number of open windows has its own rates. A number the room has not aired with yet is
  assumed in proportion – twice the windows, twice the air – until it has. The minutes
  recommended while a room is due assume every window open.
- **Open or tilted.** Without a contact that tells them apart, an airing is assigned to the rate
  it is closer to. A room that knows only one of the two takes an airing four times faster (or
  slower) for the other – once it has seen two of them: a single one may be a draught through
  an open room door. A contact that reports *tilted* and *open* (a window handle) overrides the
  guess.
- **Behind a closed cover.** An open window behind a closed shutter exchanges air far more
  slowly. If you give the window its cover, such an airing is `covered` and has a rate of its
  own. A covered window beside an uncovered open one does not count as an open window.

While a window is open, `opening` shows which of these the running airing is, and the remaining
time is predicted with that rate. Each new airing moves the learned rate by 30 % towards what it
measured.

### Rebound

Thirty minutes after closing, the room compares the excess with the lowest value of the airing.
The share that came back is the rebound – typically about a third. Until a room has measured its
own, 30 % is assumed; it never learns more than 60 %, because people in the room add moisture in
the same half hour.

### Cooling

The room also learns how fast its temperature falls per minute and per kelvin of difference to
the outdoors. From that it knows after how many minutes the tolerated cooling is used up.

This is the air at the sensors, which cools fastest in the first minutes and faster than the
room as a whole. The limit therefore never drops below half of what the outdoor temperature
allows; raise *tolerated cooling* in the house settings if airings end too early for you.

### Which airings count as evidence

An airing teaches something only if

- it lasted between 3 and 60 minutes,
- the room was at least 5 K warmer than outdoors (closer than that, wind drives the exchange,
  not the temperature difference),
- it started at least 1.5 g/m³ above the outdoor air and ended more than 0.2 above,
- it removed at least 0.3 g/m³,
- it has at least three fresh samples,
- it never rose more than 0.3 g/m³ above its start (a shower or cooking during the airing),
- the same windows were open – covered or not – for at least 90 % of it (closing two windows
  one after the other is fine),
- its contact did not switch between tilted and open, and
- Home Assistant was running the whole time: a window closed during a restart of more than two
  minutes has an unknown length. In recorded history a restart shows as silence; an airing
  during which none of the room's sources reported for 15 minutes is left out.

Every airing shows in the *last airing* sensor, whether it taught something or not.

A window left open for hours cannot be evidence, so its measurements are not kept beyond the
first hour.

### Learning from history

When a room is added, the integration reads the recorder's last ten days of the room's sensors,
contacts and covers and runs them through the same logic. A room that has been aired in that
time starts with its own rates. The *relearn from history* action does it again on request; a
history without an airing that counts leaves what the room knows untouched.

## Sensors that report late or not at all

Battery sensors report temperature and humidity separately and only when a value changes. The
integration therefore

- uses every sensor pair that has values, however long ago it reported: in a quiet room the
  last value is still the value,
- lets the wettest pair decide, and calls the air **fresh** when that pair reported in the last
  10 minutes,
- never learns from samples that are not fresh, and never says "dry enough" based on them: then
  only the limit ends an airing,
- ignores values no sensor can measure (a temperature of −127 °C, a humidity of 0 %).

A room becomes unavailable only when it has no usable temperature and humidity pair, or the
outdoor sensors have no value. A sensor with an empty battery whose integration keeps showing
its last value is not noticed; Home Assistant marks most such devices unavailable itself.

Temperatures in °F or K are converted; the integration's own sensors follow your unit system.
The thresholds in the house settings are in °C and K whatever the unit system.

## Restarts

What a room learned, a running airing and what was open last are stored and survive restarts
and reloads. Removing a room removes what it learned; removing the integration removes
everything it stored.

## The numbers

| Rule | Value | Where to change |
| --- | --- | --- |
| Airing due from, and high from | 60 %, 70 % | House settings, – |
| Aired enough at | 55 % | House settings |
| Minimum moisture excess | 1.5 g/m³ | House settings |
| Dew point margin below the pane | 1 K | House settings |
| Longest airing | 6 / 8 / 12 / 20 min | House settings |
| No countdown from | 15 °C | House settings |
| Tolerated cooling | 1.5 K | House settings |
| Glass factor, and with covers closed | 0.7, none | Room |
| Shortest airing | 3 min | – |
| Pass-through | under 60 s | – |
| Door counts after | 5 min | – |
| Session ends after closing | 2 min | – |
| Pause before the next "due" | 30 min | – |
| Rebound measured after | 30 min | – |
| Starting rate per open window (open / tilted / covered) | 0.6 / 0.1 / 0.15 per hour at 20 K | – |
| A cover counts as closed | up to 20 % open | – |
| An unavailable contact stays as it was | 1 hour | – |
| Cooling shortens the longest airing to | half, at most | – |
