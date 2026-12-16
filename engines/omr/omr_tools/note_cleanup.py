"""Readable notes for an exported score: what a transcription hears is more than what a player reads. Pure logic over
the notes of one part (dicts with start and end in seconds, pitch and velocity), before they are snapped to the grid.

- Quiet notes: a note below `QUIET_RATIO` of the part's loud notes (its 90th percentile velocity) is the bleed of
  another instrument or a ghost of the tracker, and goes.
- Very short notes: a note shorter than `SHORT_SIXTEENTHS` of a sixteenth and softer than the part's median goes (a
  short loud note is a real staccato and stays).
- Onsets a hair apart (`ONSET_MERGE_SECONDS`, a strum or a chord the tracker heard spread) start together, at the
  onset of the loudest of them, so they snap to one place of the grid instead of 2 next to each other.
- The same pitch twice at the same time is one note.
- The grid: sixteenths, unless the tempo is so fast that a sixteenth lasts less than `MIN_SIXTEENTH_SECONDS`, or the
  part hardly plays on the sixteenths between eighths (under `ODD_SIXTEENTH_SHARE` of its onsets): then eighths.
"""
from __future__ import annotations

import numpy as np

from omr_tools.grid import DUPLE_DIVISIONS, beat_position

QUIET_RATIO = 0.45
LOUD_PERCENTILE = 90
SHORT_SIXTEENTHS = 0.35
ONSET_MERGE_SECONDS = 0.035
MIN_SIXTEENTH_SECONDS = 0.1
ODD_SIXTEENTH_SHARE = 0.2
EIGHTH_DIVISIONS = 2


def cleaned_notes(notes: list[dict], beats: list[float]) -> list[dict]:
    """The notes a player reads (see the module notes), sorted by start and pitch. A note with a syllable stays."""
    if not notes:
        return []
    sixteenth = float(np.median(np.diff(beats))) / DUPLE_DIVISIONS
    velocities = [note["velocity"] for note in notes if note.get("velocity")]
    loud = float(np.percentile(velocities, LOUD_PERCENTILE)) if velocities else 0.0
    middle = float(np.median(velocities)) if velocities else 0.0

    def is_kept(note: dict) -> bool:
        if note.get("lyric"):
            return True
        velocity = note.get("velocity") or loud
        if velocity < QUIET_RATIO * loud:
            return False
        return note["end"] - note["start"] >= SHORT_SIXTEENTHS * sixteenth or velocity >= middle

    kept = sorted((note for note in notes if is_kept(note)), key=lambda note: note["start"])
    merged = _merge_onsets(kept)
    unique: dict[tuple[float, int], dict] = {}
    for note in merged:
        known = unique.get((note["start"], note["pitch"]))
        if known is None or note["end"] > known["end"]:
            unique[(note["start"], note["pitch"])] = note
    return sorted(unique.values(), key=lambda note: (note["start"], note["pitch"]))


def _merge_onsets(notes: list[dict]) -> list[dict]:
    """Notes (sorted by start) whose onsets are within `ONSET_MERGE_SECONDS` of the first of their group start at the
    onset of the group's loudest note; each keeps its end."""
    result: list[dict] = []
    group: list[dict] = []
    for note in [*notes, None]:
        if note is not None and group and note["start"] - group[0]["start"] <= ONSET_MERGE_SECONDS:
            group.append(note)
            continue
        if group:
            onset = max(group, key=lambda member: member.get("velocity") or 0)["start"]
            result.extend(dict(member, start=onset, end=max(member["end"], onset)) for member in group)
        group = [note] if note is not None else []
    return result


def grid_divisions(notes: list[dict], beats: list[float]) -> int:
    """Steps of the binary grid per beat for a part: 4 (sixteenths) or 2 (eighths), see the module notes."""
    if len(beats) < 2 or not notes:
        return DUPLE_DIVISIONS
    if float(np.median(np.diff(beats))) / DUPLE_DIVISIONS < MIN_SIXTEENTH_SECONDS:
        return EIGHTH_DIVISIONS
    steps = [round(beat_position(note["start"], beats) * DUPLE_DIVISIONS) for note in notes]
    odd = sum(1 for step in steps if step % 2)
    return EIGHTH_DIVISIONS if odd < ODD_SIXTEENTH_SHARE * len(steps) else DUPLE_DIVISIONS
