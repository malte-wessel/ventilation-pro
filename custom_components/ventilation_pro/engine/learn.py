"""What a finished airing teaches: the exchange rate per opening, the rebound, the cooling."""

from __future__ import annotations

from datetime import datetime
from math import exp, log, sqrt

from .model import (
    MAX_EVIDENCE,
    MAX_REBOUND,
    MIN_DELTA,
    MIN_START,
    REBOUND_AFTER,
    REBOUND_UNTIL,
    REFERENCE_DELTA,
    TILT_RATIO,
    Airing,
    Climate,
    Cluster,
    Learned,
    Opening,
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
# An unlabelled rate further than this factor from the only learned cluster is the other opening.
_SPLIT = sqrt(TILT_RATIO)


def reference_rate(rate: float, delta: float) -> float:
    """Normalise a rate measured at `delta` K between room and outdoors (stack effect)."""
    return rate * sqrt(REFERENCE_DELTA / max(delta, MIN_DELTA))


def rate_at(reference: float, delta: float) -> float:
    """Return the rate to expect at `delta` K from a normalised one."""
    return reference * sqrt(max(delta, MIN_DELTA) / REFERENCE_DELTA)


def cluster_rate(learned: Learned, opening: Opening) -> float:
    """Return the room's normalised rate for an opening; an unlearned one follows the other."""
    if opening is Opening.TILTED:
        if learned.tilted.sessions or not learned.open.sessions:
            return learned.tilted.rate
        return learned.open.rate / TILT_RATIO
    if learned.open.sessions or not learned.tilted.sessions:
        return learned.open.rate
    return learned.tilted.rate * TILT_RATIO


def classify(learned: Learned, reference: float) -> Opening:
    """Tell tilted from open by the nearer of the room's two rates (on a log scale)."""
    middle = cluster_rate(learned, Opening.OPEN) * cluster_rate(learned, Opening.TILTED)
    return Opening.OPEN if reference * reference >= middle else Opening.TILTED


def _minutes(session: Session, at: datetime) -> float:
    return (at - session.opened_at).total_seconds() / 60


def _fit(session: Session, start: Sample, fresh: list[Sample], closed_at: datetime) -> float:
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


def _is_evidence(session: Session, start: Sample, fresh: list[Sample], minutes: float) -> bool:
    """Whether a session says something about the room's air exchange."""
    if (
        session.mixed
        or not start.fresh
        or start.excess < MIN_START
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


def _assign(learned: Learned, rate: float, position: Opening) -> Opening:
    """Add a rate to the cluster it belongs to; return which one that is."""
    if position is Opening.UNKNOWN:
        known, slow = learned.open, learned.tilted
        if known.sessions and not slow.sessions and rate > known.rate * _SPLIT:
            # What passed for open so far was the tilted window.
            learned.tilted, learned.open = known, Cluster(rate, 1)
            return Opening.OPEN
        if slow.sessions and not known.sessions and rate < slow.rate / _SPLIT:
            learned.open, learned.tilted = slow, Cluster(rate, 1)
            return Opening.TILTED
        position = classify(learned, rate)
    cluster = learned.tilted if position is Opening.TILTED else learned.open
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
    opening = session.position
    if start is not None and _is_evidence(session, start, fresh, minutes):
        delta = start.temperature - start.outdoor
        rate = reference_rate(_fit(session, start, fresh, closed_at), delta)
        opening = _assign(learned, rate, session.position)
        if delta >= MIN_DELTA:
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
