"""Random rooms, random days: whatever the inputs, the engine keeps its promises."""

from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite
import random

from custom_components.ventilation_pro.engine.model import (
    MAX_REBOUND,
    Contact,
    HouseConfig,
    Inputs,
    Opening,
    Pair,
    Reading,
    RoomConfig,
    RoomState,
    State,
)
from custom_components.ventilation_pro.engine.room import step
from tests.python.engine.support import T0

RUNS = 150
STEPS = 300


def reading(rng: random.Random, now: datetime, low: float, high: float) -> Reading | None:
    """A value in a range, sometimes far outside it, sometimes old, sometimes missing."""
    roll = rng.random()
    if roll < 0.05:
        return None
    value = rng.choice([-127.0, 0.0, 150.0]) if roll < 0.08 else rng.uniform(low, high)
    age = timedelta(minutes=rng.choice([0, 0, 0, 1, 4, 12, 90]))
    return Reading(value, now - age)


def test_no_sequence_of_inputs_breaks_a_room() -> None:
    for seed in range(RUNS):
        rng = random.Random(seed)
        house = HouseConfig(
            rh_trigger=rng.uniform(50, 75),
            rh_target=rng.uniform(35, 49),
            delta_min=rng.uniform(0.5, 4),
            dew_margin=rng.choice([0.5, 1.0, 3.0]),
            open_threshold=rng.uniform(10, 25),
            max_drop=rng.uniform(0.5, 4),
        )
        covered_factor = rng.choice([None, 0.8])
        config = RoomConfig(house, rng.uniform(0.4, 0.8), covered_factor)
        state = RoomState()
        now = T0
        contacts = [False] * rng.randint(0, 3)
        doors = [rng.random() < 0.3 for _ in contacts]
        for _ in range(STEPS):
            now += timedelta(seconds=rng.choice([1, 20, 30, 60, 60, 180, 900, 7200]))
            contacts = [not is_open if rng.random() < 0.08 else is_open for is_open in contacts]
            inputs = Inputs(
                pairs=tuple(
                    Pair(reading(rng, now, 12, 26), reading(rng, now, 25, 99))
                    for _ in range(rng.randint(1, 2))
                ),
                outdoor_temperature=reading(rng, now, -15, 28),
                outdoor_humidity=reading(rng, now, 30, 100),
                contacts=tuple(
                    Contact(is_open, door, covered=rng.random() < 0.1)
                    for is_open, door in zip(contacts, doors, strict=True)
                ),
                room_temperature=reading(rng, now, 12, 26) if rng.random() < 0.5 else None,
                position=rng.choice([Opening.UNKNOWN] * 6 + [Opening.OPEN, Opening.TILTED]),
                covered=rng.random() < 0.1,
            )
            result = step(config, state, inputs, now)
            learned = state.learned
            for rates in learned.rates.values():
                for cluster in (rates.open, rates.tilted, rates.covered):
                    assert cluster.sessions == 0 or (isfinite(cluster.rate) and cluster.rate > 0)
            assert learned.rebound is None or 0 <= learned.rebound <= MAX_REBOUND
            assert learned.drop is None or (isfinite(learned.drop) and learned.drop >= 0)
            if result is None:
                continue
            assert result.minutes is None or result.minutes >= 3
            assert isfinite(result.glass_temperature)
            assert result.target is None or isfinite(result.target)
            open_now = state.session is not None and state.session.stretch_at is not None
            if result.state in (State.AIRING, State.CLOSE, State.OPEN):
                assert open_now, seed
            if result.state is State.AIRING:
                assert result.remaining_minutes is not None
                assert result.remaining_minutes >= 1, seed
                assert result.waiting_for is not None
            if result.state is State.CLOSE:
                assert result.remaining_minutes == 0
