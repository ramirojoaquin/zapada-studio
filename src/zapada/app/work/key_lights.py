"""Lit keys (COMP-09) without Qt: which keys of a keyboard with guide lights must be on at each instant.

The notes of the part being practiced are sent as MIDI notes on the guide channel of the keyboard and turned off when
they end. Unlike the accompaniment (`wait_mode.AccompanimentScheduler`), which goes silent on pause, the lights follow
the instant of the clock: if the wait mode stops playback on a chord, that chord stays lit until it is played."""
from __future__ import annotations

import numpy as np

from zapada.app.work.wait_mode import DEFAULT_VELOCITY, MIDI_HIGHEST, HandChoice, practiced_mask
from zapada.audio.midi_io import NoteEvent

DEFAULT_GUIDE_CHANNEL = 1  # channel 1 to 16 as keyboards show it; on the wire it is 0
FIRST_GUIDE_CHANNEL = 1
LAST_GUIDE_CHANNEL = 16
LIGHT_LEAD_SECONDS = 0.02  # a note about to start is already lit: the clock arrives a little late


def guide_wire_channel(channel: int) -> int:
    """The channel 1 to 16 of the interface as the channel number of the MIDI message (0 to 15)."""
    return min(max(channel, FIRST_GUIDE_CHANNEL), LAST_GUIDE_CHANNEL) - 1


class KeyLightScheduler:
    """The notes lit now and the messages to go from what is lit to what must be lit."""

    def __init__(self, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, velocities: np.ndarray,
                 hands: np.ndarray, choice: HandChoice) -> None:
        mask = practiced_mask(hands, choice)
        self._starts = starts[mask]
        self._ends = ends[mask]
        self._pitches = pitches[mask]
        self._velocities = velocities[mask]
        self._longest = float((self._ends - self._starts).max()) if len(self._starts) else 0.0
        self._lit: dict[int, int] = {}

    def has_notes(self) -> bool:
        return len(self._starts) > 0

    def lit_pitches(self) -> set[int]:
        return set(self._lit)

    def update(self, now: float, transpose: int) -> list[NoteEvent]:
        """Turns off what no longer applies and lights what started; it does not repeat what is already as it should
        be."""
        wanted = self._wanted(now, transpose)
        events = [NoteEvent(False, pitch, 0) for pitch in sorted(self._lit) if pitch not in wanted]
        events += [NoteEvent(True, pitch, velocity) for pitch, velocity in sorted(wanted.items())
                   if pitch not in self._lit]
        self._lit = wanted
        return events

    def silence(self) -> list[NoteEvent]:
        """Turns off everything lit (when the option goes off, the work changes or the app closes)."""
        events = [NoteEvent(False, pitch, 0) for pitch in sorted(self._lit)]
        self._lit = {}
        return events

    def _wanted(self, now: float, transpose: int) -> dict[int, int]:
        horizon = now + LIGHT_LEAD_SECONDS
        first = int(np.searchsorted(self._starts, now - self._longest, side="left"))
        last = int(np.searchsorted(self._starts, horizon, side="right"))
        wanted: dict[int, int] = {}
        for position in (np.flatnonzero(self._ends[first:last] > now) + first).tolist():
            sent = int(self._pitches[position]) + transpose
            if 0 <= sent <= MIDI_HIGHEST:
                wanted[sent] = int(self._velocities[position]) or DEFAULT_VELOCITY
        return wanted
