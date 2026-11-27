# Troubleshooting

## A room is unavailable

The room has no usable temperature and humidity pair, or the outdoor sensors have no value.

- Look under Settings → **Repairs**. If an entity the room or the house uses was renamed, removed
  or disabled, a repair issue names it (five minutes after a start at the earliest). Pick it again
  on the room's **Change room** form, or under **Configure** for the outdoor sensors.
- Otherwise the entities exist but have no numeric state: a sensor that is unavailable, or one
  that reports something that is not a number.

All rooms unavailable at once points to the outdoor sensors.

## A room is humid but never due

Airing only helps while the room's air holds more water than the outdoor air. Enable the
*moisture excess* sensor: below 1.5 g/m³ the room is not due, whatever its relative humidity. This
is common on mild, rainy days.

Also check the 30 minutes after an airing: the room does not ask again in that time.

## A room is due all the time

- The outdoor sensor is in the sun or near a wall and reads too warm or too dry.
- The glass factor is too low for the room's glazing: the room warns of condensation that never
  happens. Raise it by 0.05.

## A pane fogs and the room did not warn

Lower the room's glass factor by 0.05. Roof windows and panes behind curtains are colder than the
default assumes.

## A window is open, but there is no countdown

The room needed no airing when the window opened: it would not have been `due` with its windows
closed. The state is `open` then, as in mild weather. A countdown starts if the room turns humid
while the window is open.

A sensor right next to an open window can start one all the same: it cools, and the same water
then reads as a higher relative humidity.

## It says "close" after three minutes

The room reached its target within those minutes, or became so dry that the outdoor air has
nothing more to take. Three minutes is the shortest airing.

It also happens when a sensor next to the open window cools and reads humid for that reason
alone: the airing it starts has met its target from the first moment.

## Airings end earlier than the table in the house settings says

The room has learned that it cools fast and shortens the limit so it does not lose more than the
*tolerated cooling* (1.5 K), down to half the table's value. The air exchange rate sensor shows
the learned `temperature_drop`. Raise the tolerated cooling if that is too cautious for you.

## A window is shown as open although it is closed

Its contact is unavailable: for an hour the room goes by what it said last. After that the window
counts as closed.

## The minutes are always the limit

- The room has not learned its rate yet. Enable the *air exchange rate* sensor: `learned` is
  `false` and the rate is the starting value of 0.6 per hour. A few airings change that.
- The target cannot be reached: the outdoor air is too humid for 55 % indoors. `target` is empty
  then.
- The window is tilted, or a shutter is down in front of it. Both exchange air several times
  slower; `opening` shows what the room takes it for.
- Not every window is open. The minutes shown while a room is due assume all of them.

## A room learned nothing from its airings

Enable the *last airing* sensor. An airing without a `rate` taught nothing; the usual reasons are

- shorter than 3 or longer than 60 minutes,
- the room was hardly more humid than the outdoor air, or less than 5 K warmer,
- the sensors reported fewer than three values during the airing,
- humidity rose during the airing (shower, cooking),
- windows were opened or closed half way through, or a cover moved,
- Home Assistant restarted during the airing.

See [which airings count](how-it-works.md#which-airings-count-as-evidence).

## A new room starts with the defaults

Learning from history needs the recorder, the contacts and sensors in its history, and at least
one airing in the last ten days that counts as evidence. Without that the room simply learns from
its next airings. `ventilation_pro.relearn_from_history` reads the history again; it replaces what
a room knows only if the history teaches something.

## A door triggers airings

Mark its contact as a door in the room's second step. Doors count only after five minutes open.

## Debug logging

```yaml
logger:
  logs:
    custom_components.ventilation_pro: debug
```

Every finished airing is logged with its duration, the excess before and after, the rate it
taught and what the room has learned since. **Download diagnostics** on the integration gives
the same per room as a file.
