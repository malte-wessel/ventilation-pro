# Changelog

## 0.1.0-beta.2 – unreleased

- A window opened in a room that needs no airing is `open`: no countdown and no `close`. Before,
  every open window counted down at least three minutes and then asked to be closed. A room that
  turns humid while its window is open becomes an airing from that moment.
- This includes a humid room whose outdoor air is too wet to help: it no longer says `close`
  after three minutes, it says nothing.
- While a window is open, a room is judged as its air would read at the temperature from before
  the window opened. A sensor cooled by the open window no longer makes the room look humid, and
  a thermostat under it no longer raises the condensation risk.
- An airing during which the room gets clearly wetter allows for the moisture that returns from
  the wetter air.
- Stored data moves to version 1.3. Going back to 0.1.0-beta.1 afterwards is refused.

## 0.1.0-beta.1 – 2026-11-27

Initial release.
