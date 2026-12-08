"""El corte por nivel de exigencia que usan los tests de presencia: las notas que pasan las 3 pruebas y cuántas no."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from zapada.transcription.note_presence import BLEED_BELOW_DB, TrackAudio, score_notes


@dataclass(frozen=True)
class PresenceResult:
    """Las notas que quedan y cuántas se descartaron: fuera de los tramos activos, por sangrado y por ruido."""

    notes: list[dict]
    dropped_silent: int
    dropped_bleed: int
    dropped_noise: int


def gate_notes(notes: list[dict], track: TrackAudio, mix_levels: np.ndarray | None = None,
               source: TrackAudio | None = None, bleed_below_db: float = BLEED_BELOW_DB,
               family: str = "", strictness: int = 0) -> PresenceResult:
    scores = score_notes(notes, track, mix_levels, source, bleed_below_db, family)
    kept, silent, bleed, noise = [], 0, 0, 0
    for note, score in zip(notes, scores, strict=True):
        reason = score.failed_check(strictness)
        if reason is None:
            kept.append(note)
        elif reason == "silent":
            silent += 1
        elif reason == "bleed":
            bleed += 1
        else:
            noise += 1
    return PresenceResult(kept, silent, bleed, noise)
