"""Moist air: the numbers agree with psychrometric tables and with each other."""

from __future__ import annotations

import pytest

from custom_components.ventilation_pro.engine.psychro import (
    absolute_humidity,
    dew_point,
    glass_temperature,
    humidity_at_dew_point,
    saturation_pressure,
)


@pytest.mark.parametrize(
    ("temperature", "humidity", "expected"),
    [(20.0, 50.0, 8.65), (0.0, 100.0, 4.85), (22.0, 60.0, 11.65), (-5.0, 80.0, 2.73)],
)
def test_absolute_humidity_matches_the_tables(
    temperature: float, humidity: float, expected: float
) -> None:
    assert absolute_humidity(temperature, humidity) == pytest.approx(expected, abs=0.05)


@pytest.mark.parametrize(
    ("temperature", "humidity", "expected"),
    [(20.0, 50.0, 9.26), (19.0, 55.0, 9.76), (22.0, 100.0, 22.0), (5.0, 30.0, -11.17)],
)
def test_dew_point_matches_the_tables(temperature: float, humidity: float, expected: float) -> None:
    assert dew_point(temperature, humidity) == pytest.approx(expected, abs=0.05)


def test_saturation_pressure_at_the_freezing_point() -> None:
    assert saturation_pressure(0.0) == pytest.approx(6.112)


def test_air_at_its_dew_point_holds_the_same_water() -> None:
    dew = dew_point(21.0, 58.0)
    assert humidity_at_dew_point(dew, 21.0) == pytest.approx(absolute_humidity(21.0, 58.0))


def test_the_pane_sits_between_outdoors_and_the_room() -> None:
    assert glass_temperature(-5.0, 20.0, 0.7) == pytest.approx(12.5)
    assert glass_temperature(-5.0, 20.0, 0.55) == pytest.approx(8.75)
    assert glass_temperature(20.0, 20.0, 0.7) == pytest.approx(20.0)
