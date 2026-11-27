"""Sessions: from a contact opening to the room's air after closing, pass-throughs left out."""

from __future__ import annotations

from datetime import datetime

from .learn import conclude, settle
from .model import END_DELAY, MAX_EVIDENCE, Climate, Inputs, Opening, RoomState, Sample, Session


def _sample(climate: Climate) -> Sample:
    return Sample(
        at=climate.at,
        excess=climate.excess,
        temperature=climate.temperature,
        outdoor=climate.outdoor_temperature,
        fresh=climate.fresh,
    )


def _finish(state: RoomState, session: Session, closed_at: datetime) -> None:
    state.session = None
    if not session.counts(closed_at):
        return  # a pass-through or a bounce: as if nothing had been open
    state.closed_at = closed_at
    state.rebound = None
    conclude(state, session, closed_at)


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
        session.samples.append(_sample(climate))
    elif session.samples and climate.at == newest:
        session.samples[-1] = _sample(climate)
    # A window left open for hours would collect – and store – thousands of samples that can
    # no longer teach anything; the newest one is enough to tell tilted from open. An airing of
    # just under the maximum still gets its samples from the minutes after closing.
    if climate.at - session.opened_at > MAX_EVIDENCE + END_DELAY:
        del session.samples[:-1]


def advance(state: RoomState, inputs: Inputs, climate: Climate | None, now: datetime) -> None:
    """Follow the room's contacts and collect what the open session measures."""
    session = state.session
    if session and session.closed_at and now - session.closed_at >= END_DELAY:
        _finish(state, session, session.closed_at)
        session = None
    if climate is not None:
        settle(state, climate, now)
    is_open = any(contact.open for contact in inputs.contacts)
    window = any(contact.open and not contact.door for contact in inputs.contacts)
    if session is None:
        if not is_open:
            return
        session = state.session = Session(
            opened_at=now,
            start=_sample(climate) if climate else None,
            door_only=not window,
            stretch_at=now,
        )
    elif is_open and session.stretch_at is None:  # reopened before the session ended
        session.stretch_at = now
        session.closed_at = None
    elif not is_open and session.stretch_at is not None:
        session.open_time += now - session.stretch_at
        session.stretch_at = None
        session.closed_at = now
    if window:
        session.door_only = False
    _observe(session, inputs.position, climate)
