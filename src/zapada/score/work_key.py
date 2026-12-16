"""The key of a work, the same one the app shows, and the key a transposing instrument reads it in. Pure logic over the
work folder, without Qt or music21.

The work's key, in order: the one the person chose in the score viewer (`staff_key` of view.json), the key of the
chords analyzed from the audio (analysis/chords.json), and otherwise the key the multitrack estimates from the notes of
the keyboard and melodic lanes, each note weighing as long as it lasts (zapada.works.multitrack).
"""
from __future__ import annotations

import logging

import numpy as np

from zapada.chords.document import document_key, read_chords_file
from zapada.errors import CodedError
from zapada.score.harmony import ALL_KEYS, Key, find_key
from zapada.transcription.notes_io import read_notes_file
from zapada.works.multitrack import DRAWING_KEYS, DRAWING_MELODIC, build_lanes, estimate_notes_key
from zapada.works.view_state import VIEW_FILE_NAME, ViewStateError, read_view_file
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

HARMONIC_DRAWINGS = frozenset({DRAWING_KEYS, DRAWING_MELODIC})


def chosen_key(paths: WorkPaths) -> Key | None:
    view_file = paths.transcription_dir / VIEW_FILE_NAME
    if not view_file.is_file():
        return None
    try:
        label = read_view_file(view_file).staff_key
    except ViewStateError as error:
        logger.warning("The view settings of %s cannot be read for the key: %s", paths.root, error)
        return None
    return find_key(label) if label else None


def chords_key(paths: WorkPaths) -> Key | None:
    if not paths.chords_file.is_file():
        return None
    try:
        return document_key(read_chords_file(paths.chords_file))
    except CodedError as error:
        logger.warning("The chords of %s cannot be read for the key: %s", paths.root, error)
        return None


def notes_key(paths: WorkPaths) -> Key | None:
    """The multitrack's estimate: the notes of every keyboard and melodic lane."""
    note_sets = []
    for lane in build_lanes(paths.root):
        if lane.drawing not in HARMONIC_DRAWINGS or not lane.has_notes:
            continue
        notes, _pedal = read_notes_file(paths.notes_file(lane.notes_source))
        if notes:
            note_sets.append(([note["start"] for note in notes], [note["end"] for note in notes],
                              [note["pitch"] for note in notes]))
    if not note_sets:
        return None
    starts, ends, pitches = (np.concatenate([np.asarray(notes[index], dtype=float) for notes in note_sets])
                             for index in range(3))
    return estimate_notes_key(starts, ends, pitches.astype(int))


def work_key(paths: WorkPaths) -> Key | None:
    """The key the app shows for the work; None when there are no pitched notes to tell it."""
    return chosen_key(paths) or chords_key(paths) or notes_key(paths)


def written_key(key: Key, transposition: int) -> Key:
    """The key a transposing instrument reads (`transposition`: sounding minus written, in semitones), spelled as the
    key signature with the fewest accidentals: never 7 sharps when 5 flats say the same."""
    pitch_class = (key.tonic_pitch_class() - transposition) % 12
    candidates = [candidate for candidate in ALL_KEYS
                  if candidate.mode == key.mode and candidate.tonic_pitch_class() == pitch_class]
    return min(candidates, key=lambda candidate: abs(candidate.sharps))
