# Installing and removing

## Requirements

- Home Assistant 2026.10 or newer.
- An outdoor **temperature** and an outdoor **relative humidity** sensor (a weather station; a
  `weather` entity alone is not enough).
- Per room at least one temperature and one relative humidity sensor at the same spot – most
  radiator thermostats and room sensors have both.
- Optional, but needed for the countdown and "close": window and door contact sensors.
- Optional: the covers (shutters, blinds) in front of windows.
- Optional: the recorder (on by default). A new room learns from its history.

## Install with HACS

1. HACS → ⋮ → **Custom repositories** → `https://github.com/malte-wessel/ventilation-pro`,
   type *Integration*.
2. Download **Ventilation Pro** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → *Ventilation Pro*.

## Install by hand

Copy `custom_components/ventilation_pro` from a release into your `config/custom_components`
folder and restart Home Assistant.

## Updating

Update in HACS and restart. What rooms learned is kept. A version that changes the stored format
converts it. Going back to an older version than the one that wrote the store does not work: the
store is left untouched, and the integration says so instead of loading. Install the newer
version again, or remove the integration and add it anew.

## Removing

1. Settings → Devices & services → **Ventilation Pro** → ⋮ → **Delete**.
2. Remove the download in HACS (or delete the folder), then restart.

Do it in this order: deleting the integration in Home Assistant is what cleans up.

| What | After deleting the integration |
| --- | --- |
| Entities and devices of every room and of the house | Removed |
| What rooms learned (`.storage/ventilation_pro`) | Removed |
| Repair issues | Removed |
| Your sensors, contacts, areas, dashboards and automations | Untouched – the integration only reads them. Dashboards and automations that used its entities need editing. |
| Recorded history and long-term statistics of its sensors | Kept by Home Assistant until the recorder purges them; statistics can be removed under Developer tools → Statistics. |

Removing a single room (⋮ → **Delete** on the room) removes that room's device, entities and
what it learned.

To start over without removing anything, use the `ventilation_pro.reset_learning` action.
