"""Moist air: absolute humidity, dew point and the temperature of the coldest pane (Magnus)."""

from __future__ import annotations

from math import exp, log

# Magnus coefficients over water, the pair most hygrometers and template helpers use.
_A = 17.62
_B = 243.12


def saturation_pressure(temperature: float) -> float:
    """Return the saturation vapour pressure in hPa at `temperature` °C."""
    return 6.112 * exp(_A * temperature / (_B + temperature))


def _density(pressure: float, temperature: float) -> float:
    """Return g/m³ of water vapour at a vapour pressure (hPa) and an air temperature (°C)."""
    return 216.7 * pressure / (273.15 + temperature)


def absolute_humidity(temperature: float, humidity: float) -> float:
    """Return the absolute humidity in g/m³ at `temperature` °C and `humidity` % RH."""
    return _density(humidity / 100 * saturation_pressure(temperature), temperature)


def dew_point(temperature: float, humidity: float) -> float:
    """Return the dew point in °C at `temperature` °C and `humidity` % RH (above 0)."""
    gamma = log(humidity / 100) + _A * temperature / (_B + temperature)
    return _B * gamma / (_A - gamma)


def humidity_at_dew_point(dew: float, temperature: float) -> float:
    """Return the absolute humidity in g/m³ of air at `temperature` °C whose dew point is `dew`."""
    return _density(saturation_pressure(dew), temperature)


def glass_temperature(outdoor: float, room: float, factor: float) -> float:
    """Return the estimated temperature of the coldest pane.

    `factor` is how far the inner pane surface sits from the outdoor towards the room temperature:
    0.7 for ordinary double glazing, lower for roof windows and old panes.
    """
    return outdoor + factor * (room - outdoor)
