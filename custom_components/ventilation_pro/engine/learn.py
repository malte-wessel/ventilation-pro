"""What a finished airing teaches: the exchange rate per opening, the rebound, the cooling."""

from __future__ import annotations

from datetime import datetime
from math import exp, log, sqrt

from .model import (
    COVER_RATIO,
    MAX_EVIDENCE,
    MAX_REBOUND,
    MIN_DELTA,
    MIN_START,
    REBOUND_AFTER,
    REBOUND_UNTIL,
    REFERENCE_DELTA,
    SEED_RATE,
    SWAP_FACTOR,
    TILT_RATIO,
    Airing,
    Climate,
    Cluster,
    Learned,
    Opening,
    Rates,
    Rebound,
    RoomState,
    Sample,
    Session,
)

# How much a new measurement moves a learned value.
ALPHA = 0.3
# An airing is evidence if it lasted this many minutes, …
MIN_MINUTES = 3.0
MAX_MINUTES = MAX_EVIDENCE.total_seconds() / 60
# … ended above this excess (below, the sensors' 0.1 g/m³ steps dominate), …
MIN_END = 0.2
# … removed at least this much, had this many fresh samples, …
MIN_REMOVED = 0.3
MIN_SAMPLES = 3
# … and never rose this far above its start (a shower, cooking: another source of moisture).
MAX_RISE = 0.3
# A least-squares fit needs a long airing and several samples while open: the sensors lag a
# minute or two, which flattens the start of a short one. Shorter airings compare start and end.
FIT_MINUTES = 15.0
FIT_SAMPLES = 5
# Two rates within this factor of each other are the same way of opening.
_SPLIT = sqrt(TILT_RATIO)


def reference_rate(rate: float, delta: float) -> float:
    """Normalise a rate measured at `delta` K between room and outdoors (stack effect)."""
    return rate * sqrt(REFERENCE_DELTA / max(delta, MIN_DELTA))


def rate_at(reference: float, delta: float) -> float:
    """Return the rate to expect at `delta` K from a normalised one."""
    return reference * sqrt(max(delta, MIN_DELTA) / REFERENCE_DELTA)


def _mode_rate(rates: Rates, opening: Opening) -> float:
    """Return the rate of one way of opening; an unlearned one follows a learned one."""
    if rates.open.sessions:
        wide = rates.open.rate
    elif rates.tilted.sessions:
        wide = rates.tilted.rate * TILT_RATIO
    else:
        wide = rates.covered.rate * COVER_RATIO
    if opening is Opening.TILTED:
        return rates.tilted.rate if rates.tilted.sessions else wide / TILT_RATIO
    if opening is Opening.COVERED:
        return rates.covered.rate if rates.covered.sessions else wide / COVER_RATIO
    return wide


def cluster_rate(learned: Learned, opening: Opening, windows: int = 1) -> float:
    """Return the room's normalised rate for a way of opening and a number of open windows.

    What the room has not learned follows what it has: another way of opening by its usual
    ratio, another number of windows in proportion – twice the windows, twice the air.
    """
    known = [count for count, rates in learned.rates.items() if rates.sessions]
    if not known:
        seed = Rates(open=Cluster(SEED_RATE, 1))
        return _mode_rate(seed, opening) * windows
    nearest = min(known, key=lambda count: (abs(count - windows), count))
    return _mode_rate(learned.rates[nearest], opening) * windows / nearest


def classify(learned: Learned, reference: float, windows: int = 1) -> Opening:
    """Tell tilted from open by the nearer of the room's two rates (on a log scale)."""
    middle = cluster_rate(learned, Opening.OPEN, windows) * cluster_rate(
        learned, Opening.TILTED, windows
    )
    return Opening.OPEN if reference * reference >= middle else Opening.TILTED


def _minutes(session: Session, at: datetime) -> float:
    return (at - session.opened_at).total_seconds() / 60


def _fit(session: Session, start: Climate, fresh: list[Sample], closed_at: datetime) -> float:
    """Return the decay per minute of the excess while the session was open."""
    minutes = _minutes(session, closed_at)
    during = [sample for sample in fresh if sample.at <= closed_at]
    if minutes >= FIT_MINUTES and len(during) >= FIT_SAMPLES:
        points = [(0.0, log(start.excess))]
        points += [(_minutes(session, sample.at), log(sample.excess)) for sample in during]
        mean_t = sum(t for t, _ in points) / len(points)
        mean_y = sum(y for _, y in points) / len(points)
        slope = sum((t - mean_t) * (y - mean_y) for t, y in points) / sum(
            (t - mean_t) ** 2 for t, _ in points
        )
        if slope < 0:
            return -slope
    lowest = min(sample.excess for sample in fresh)
    return log(start.excess / lowest) / minutes


def _is_evidence(session: Session, start: Climate, fresh: list[Sample], minutes: float) -> bool:
    """Whether a session says something about the room's air exchange."""
    if (
        session.mixed
        or session.interrupted
        or not session.steady
        or start.excess < MIN_START
        or start.temperature - start.outdoor_temperature < MIN_DELTA
        or not MIN_MINUTES <= minutes <= MAX_MINUTES
        or len(fresh) < MIN_SAMPLES
    ):
        return False
    lowest = min(sample.excess for sample in fresh)
    highest = max(sample.excess for sample in fresh)
    return (
        lowest > MIN_END
        and start.excess - lowest >= MIN_REMOVED
        and highest <= start.excess + MAX_RISE
    )


def _average(old: float, new: float) -> float:
    return old + ALPHA * (new - old)


def _confirmed(rates: Rates, rate: float) -> bool:
    """Whether a rate far off what the room knows has now been seen twice.

    The first one is only remembered: one airing several times faster than usual may be a
    draught through an open room door or a gust, and must not turn everything the room learned
    into "that was the tilted window".
    """
    seen, rates.candidate = rates.candidate, rate
    if seen is None or not 1 / _SPLIT <= rate / seen <= _SPLIT:
        return False
    rates.candidate = None
    return True


def _assign(learned: Learned, rate: float, position: Opening, windows: int) -> Opening:
    """Add a rate to the cluster it belongs to; return which one that is."""
    rates = learned.rates.setdefault(windows, Rates())
    if position is Opening.UNKNOWN:
        known, slow = rates.open, rates.tilted
        if known.sessions and not slow.sessions and rate > known.rate * SWAP_FACTOR:
            if _confirmed(rates, rate):
                # What passed for open so far was the tilted window.
                rates.tilted, rates.open = known, Cluster(rate, 2)
            return Opening.OPEN
        if slow.sessions and not known.sessions and rate < slow.rate / SWAP_FACTOR:
            if _confirmed(rates, rate):
                rates.open, rates.tilted = slow, Cluster(rate, 2)
            return Opening.TILTED
        position = classify(learned, rate, windows)
    cluster: Cluster = getattr(rates, position.value)
    # Rates differ by factors, so they average on a log scale; the first one replaces the seed.
    cluster.rate = exp(_average(log(cluster.rate), log(rate))) if cluster.sessions else rate
    cluster.sessions += 1
    return position


def conclude(state: RoomState, session: Session, closed_at: datetime) -> None:
    """Record a finished airing, and learn from it if it is evidence."""
    learned = state.learned
    minutes = _minutes(session, closed_at)
    start = session.start
    fresh = [sample for sample in session.samples if sample.fresh]
    lowest = min((sample.excess for sample in fresh), default=None)
    rate = None
    opening = session.label
    if start is not None and _is_evidence(session, start, fresh, minutes):
        delta = start.temperature - start.outdoor_temperature
        rate = reference_rate(_fit(session, start, fresh, closed_at), delta)
        opening = _assign(learned, rate, session.label, session.windows)
        cooled = max(start.temperature - min(sample.temperature for sample in fresh), 0.0)
        drop = cooled / (minutes * delta)
        learned.drop = drop if learned.drop is None else _average(learned.drop, drop)
        day = closed_at.date().isoformat()
        if day != learned.last_day:
            learned.days += 1
            learned.last_day = day
        state.rebound = Rebound(closed_at, start.excess, min(s.excess for s in fresh))
    learned.last = Airing(
        closed_at=closed_at,
        minutes=round(minutes, 1),
        start_excess=start.excess if start else None,
        end_excess=lowest,
        rate=rate,
        opening=opening,
        windows=session.windows,
    )


def settle(state: RoomState, climate: Climate, now: datetime) -> None:
    """Measure how much moisture came back after the last airing, once it is time."""
    watch = state.rebound
    if watch is None or now - watch.closed_at < REBOUND_AFTER:
        return
    if now - watch.closed_at > REBOUND_UNTIL:
        state.rebound = None
        return
    if not climate.fresh or state.session is not None:
        return  # wait for a fresh sample with the windows closed, until the time is up
    state.rebound = None
    share = (climate.excess - watch.end_excess) / (watch.start_excess - watch.end_excess)
    if share > 1:
        return  # wetter than before the airing: something else added moisture
    share = min(max(share, 0.0), MAX_REBOUND)
    learned = state.learned
    learned.rebound = share if learned.rebound is None else _average(learned.rebound, share)
