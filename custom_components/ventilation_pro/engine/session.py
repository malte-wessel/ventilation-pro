"""Sessions: from a contact opening to the room's air after closing, pass-throughs left out."""

from __future__ import annotations

from datetime import datetime

from .learn import conclude, settle
from .model import END_DELAY, MAX_EVIDENCE, Climate, Inputs, Opening, RoomState, Sample, Session


def as_sample(climate: Climate) -> Sample:
    """Return what a session keeps of the air at one moment."""
    return Sample(
        at=climate.at,
        excess=climate.excess,
        temperature=climate.temperature,
        fresh=climate.fresh,
    )


def _finish(state: RoomState, session: Session, closed_at: datetime) -> None:
    state.session = None
    if not session.counts(closed_at):
        return  # a pass-through or a bounce: as if nothing had been open
    state.closed_at = closed_at
    state.rebound = None
    conclude(state, session, closed_at)


def _count_time(session: Session, now: datetime) -> None:
    """Add the time since the last look to the windows that were open during it."""
    if now - session.opened_at > MAX_EVIDENCE + END_DELAY:
        return  # too long to teach anything: nothing left to keep count of (or to store)
    elapsed = (now - (session.count_at or now)).total_seconds()
    key = (session.count, session.covered)
    session.seconds[key] = session.seconds.get(key, 0.0) + elapsed
    session.count_at = now


def _observe(session: Session, position: Opening, climate: Climate | None) -> None:
    if position is not Opening.UNKNOWN:
        if session.position not in (Opening.UNKNOWN, position):
            session.mixed = True
        session.position = position
    if climate is None:
        return
    # Only new reports are samples, and only those from after the opening. Temperature and
    # humidity that arrive at the same moment are one report: the second completes the first.
    newest = session.samples[-1].at if session.samples else session.opened_at
    if climate.at > newest:
        session.samples.append(as_sample(climate))
    elif session.samples and climate.at == newest:
        session.samples[-1] = as_sample(climate)
    # A window left open for hours would collect – and store – thousands of samples that can
    # no longer teach anything; the newest one is enough to tell tilted from open. An airing of
    # just under the maximum still gets its samples from the minutes after closing.
    if climate.at - session.opened_at > MAX_EVIDENCE + END_DELAY:
        del session.samples[:-1]


def _was_no_airing_yet(session: Session, now: datetime, *, window: bool) -> bool:
    """Whether a session that goes on now has only been pass-throughs or a door so far."""
    if session.stretch_at is None:  # reopened: was it an airing before it closed?
        return not session.counts(now)
    # A window opens next to a door that has not been open long enough to show as an airing.
    return window and session.door_only and not session.shows(now)


def interrupt(state: RoomState) -> None:
    """Mark the running session as one that Home Assistant did not watch all the time.

    A window closed while it was down looks as if it closed when it came back, so the airing's
    length – and with it the rate – is not known.
    """
    if state.session is not None:
        state.session.interrupted = True


def advance(state: RoomState, inputs: Inputs, climate: Climate | None, now: datetime) -> None:
    """Follow the room's contacts and collect what the open session measures."""
    session = state.session
    if session and session.closed_at and now - session.closed_at >= END_DELAY:
        _finish(state, session, session.closed_at)
        session = None
    if climate is not None:
        settle(state, climate, now)
    # A window behind a closed cover hardly exchanges air: beside an uncovered one it does not
    # count, and if every open one is covered the airing is a covered one.
    uncovered = sum(contact.open and not contact.covered for contact in inputs.contacts)
    behind_covers = sum(contact.open and contact.covered for contact in inputs.contacts)
    count = uncovered or behind_covers
    covered = not uncovered
    window = any(contact.open and not contact.door for contact in inputs.contacts)
    if session is not None and count and _was_no_airing_yet(session, now, window=window):
        # What was open before did not count: the airing starts now, not at a door someone
        # walked through two minutes ago.
        session = state.session = None
    if session is None:
        if not count:
            return
        session = state.session = Session(
            opened_at=now,
            start=climate,
            door_only=True,
            stretch_at=now,
            count=count,
            covered=covered,
            count_at=now,
        )
    elif count and session.stretch_at is None:  # reopened before the session ended
        session.stretch_at = now
        session.closed_at = None
        session.count, session.covered, session.count_at = count, covered, now
    elif not count and session.stretch_at is not None:
        _count_time(session, now)
        session.count_at = None
        session.open_time += now - session.stretch_at
        session.stretch_at = None
        session.closed_at = now
    elif count:
        _count_time(session, now)
        session.count, session.covered = count, covered
    if window:
        session.door_only = False
    _observe(session, inputs.position, climate)
