"""What the lanes and the mixer strips of a recorded track show besides the usual: its versions, which one sounds,
whether it is armed and what is being recorded. The work view fills it from TakesSession (zapada.app.work)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class RecordedVersion:
    """A take of the track: its id, its name ("Take 2") and the stretch of the work it covers, in seconds."""

    take_id: str
    name: str
    start_seconds: float
    end_seconds: float


@dataclass(frozen=True)
class RecordedLaneInfo:
    """A recorded track as its lane shows it: `term` is its name in the mixer and the lanes (`take-<id>`), `file` the
    file of the take that sounds (None while it has no takes)."""

    term: str
    track_id: str
    name: str
    instrument: str
    versions: tuple[RecordedVersion, ...]
    active_take: str
    file: Path | None
    # The instrument chosen for the track is a voice: it can be transcribed into lyrics.
    is_voice: bool = False


@dataclass(frozen=True)
class RecordingProgress:
    """What is being recorded into a lane, for the live waveform: the work second of the first block, the seconds each
    block lasts and the peak (0 to 1) of each block."""

    term: str
    start_seconds: float
    block_seconds: float
    peaks: np.ndarray
