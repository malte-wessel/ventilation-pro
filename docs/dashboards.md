# Dashboards and automations

The integration provides entities only. These examples use Home Assistant's built-in cards.

## A room tile

```yaml
type: tile
entity: sensor.kitchen_ventilation
name: Kitchen
state_content:
  - state
  - remaining_minutes
```

## A badge that only shows when there is something to do

```yaml
type: entity
entity: sensor.kitchen_ventilation
name: Kitchen
visibility:
  - condition: state
    entity: sensor.kitchen_ventilation
    state:
      - due
      - close
```

## All rooms that are due

```yaml
type: markdown
content: >-
  {% set rooms = state_attr('sensor.ventilation_rooms_to_ventilate', 'rooms') or [] %}
  {{ 'Air: ' ~ rooms | join(', ') if rooms else 'No room needs airing.' }}
```

## Colour by severity

`severity` is `ok`, `elevated` or `high`. Cards that take a colour template can map it:

```yaml
{{ {'high': 'red', 'elevated': 'orange'}.get(state_attr('sensor.kitchen_ventilation', 'severity'), 'green') }}
```

## Minutes on a tile

While a window is open show the countdown, otherwise the recommended duration:

```yaml
{% set s = 'sensor.kitchen_ventilation' %}
{% set left = state_attr(s, 'remaining_minutes') %}
{{ left if left is not none else state_attr(s, 'minutes') }}
```

## A notification, if you want one

The integration sends none. An automation can:

```yaml
alias: Kitchen is due for airing
triggers:
  - trigger: state
    entity_id: sensor.kitchen_ventilation
    to: due
    # not after a reload or restart, when the sensor comes back from "unavailable"
    not_from:
      - unavailable
      - unknown
    for: "00:30:00"
conditions:
  - condition: time
    after: "07:00:00"
    before: "22:00:00"
actions:
  - action: notify.mobile_app_phone
    data:
      title: Air the kitchen
      message: >-
        {{ state_attr('sensor.kitchen_ventilation', 'minutes') }} minutes with the window wide open.
```

And one for when the airing is done (a window opened in a room that needed no airing never
reaches `close`; a reminder for those is a matter for your heating):

```yaml
alias: Close the kitchen window
triggers:
  - trigger: state
    entity_id: sensor.kitchen_ventilation
    from: airing
    to: close
    for: "00:02:00"
actions:
  - action: notify.mobile_app_phone
    data:
      message: The kitchen is aired. Close the window.
```

## Before the panes fog

```yaml
alias: Bedroom window is about to fog
triggers:
  - trigger: state
    entity_id: binary_sensor.bedroom_ventilation_condensation_risk
    to: "on"
    for: "00:20:00"
actions:
  - action: notify.mobile_app_phone
    data:
      message: The bedroom window is about to fog. Air the room.
```
