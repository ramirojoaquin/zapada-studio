"""The sensitivity reaching the engines (zapada.transcription.engine_levels): the levels of the notes only a permissive
pass gives, in Basic Pitch and SwiftF0, and the 4th presence score they become."""
from __future__ import annotations

import numpy as np
import pytest

from zapada.transcription.engine_levels import (
    LEVEL_KEY,
    USUAL_LEVEL,
    add_permissive_events,
    event_level,
    level_from_value,
)
from zapada.transcription.note_choices import NoteCandidates, PresenceScores, choose_notes, is_valid_scores
from zapada.transcription.note_presence import DISCARDED_LEVEL
from zapada.transcription.pitch_tracking import NOTE_VOICING_THRESHOLD, PERMISSIVE_VOICING_THRESHOLDS
from zapada.transcription.track_transcription import PITCH_ENGINE_DIR


def event(pitch: int, start: float, end: float) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "amplitude": 0.5}


def test_a_permissive_value_gets_a_level_from_just_below_the_usual_threshold_to_the_loosest():
    assert level_from_value(0.299, 0.3, 0.15) == -1
    assert [level_from_value(value, NOTE_VOICING_THRESHOLD, PERMISSIVE_VOICING_THRESHOLDS[-1])
            for value in PERMISSIVE_VOICING_THRESHOLDS] == [-4, -7, -10]
    assert level_from_value(0.4, 0.5, 0.3) == -5
    with pytest.raises(ValueError):
        level_from_value(0.2, 0.15, 0.3)


def test_the_permissive_events_add_only_what_the_usual_pass_did_not_find():
    usual = [event(60, 1.0, 2.0)]
    permissive = [event(60, 1.5, 2.5), event(64, 1.5, 2.5), event(64, 1.6, 2.0), event(67, 0.2, 0.4)]
    levels = iter([-3, -20])
    events = add_permissive_events(usual, permissive, lambda _event: next(levels))
    assert [(found["pitch"], found["start"], found[LEVEL_KEY]) for found in events] == [
        (67, 0.2, -10), (60, 1.0, USUAL_LEVEL), (64, 1.5, -3)]


def test_an_event_without_a_level_is_usual():
    assert event_level(event(60, 0, 1)) == USUAL_LEVEL
    assert event_level({**event(60, 0, 1), LEVEL_KEY: -6}) == -6
    assert event_level({**event(60, 0, 1), LEVEL_KEY: True}) == USUAL_LEVEL


def test_a_note_of_the_permissive_pass_shows_only_from_the_sensitivity_its_level_reaches():
    scores = PresenceScores(10, 10, 10, -6)
    assert scores.to_list() == [10, 10, 10, -6]
    assert is_valid_scores([10, 10, 10]) and is_valid_scores([10, 10, 10, -6])
    notes = [{"pitch": 60, "start": 0.0, "end": 1.0, "velocity": 80, "hand": None, "presence": scores.to_list()},
             {"pitch": 62, "start": 1.0, "end": 2.0, "velocity": 80, "hand": None, "presence": [10, 10, 10]}]
    for sensitivity, expected in ((5, [62]), (6, [60, 62]), (0, [62])):
        choice = choose_notes(candidates_of(notes, []), sensitivity)
        assert [note["pitch"] for note in choice.notes] == expected
    assert choose_notes(candidates_of(notes, []), 0).dropped_engine == 1
    discarded = [PresenceScores(10, 10, 10, DISCARDED_LEVEL)]
    assert choose_notes(candidates_of(notes, discarded), 10).dropped_engine == 1


def candidates_of(notes: list[dict], discarded: list[PresenceScores]) -> NoteCandidates:
    return NoteCandidates("track-bass", "swift-f0", "0.3.0", "bass-4-string", "polyphonic", 0, 1.0, "", notes,
                          discarded, None)


@pytest.fixture
def pitch_engine(monkeypatch):
    monkeypatch.syspath_prepend(str(PITCH_ENGINE_DIR))


def test_swift_f0_gives_a_soft_note_only_at_a_lower_confidence_with_its_level(pitch_engine):
    import swift_f0_notes
    from swift_f0 import FRAME_PERIOD, PitchResult

    timestamps = np.arange(round(3.0 / FRAME_PERIOD)) * FRAME_PERIOD
    pitch_hz = np.where(timestamps < 1.5, 440.0, 330.0)
    # A clear A4, then an E4 at confidence 0.22: under the usual 0.3, over the permissive 0.2.
    confidence = np.where(timestamps < 0.2, 0.01, np.where(timestamps < 1.3, 0.95, np.where(
        (timestamps > 1.6) & (timestamps < 2.6), 0.22, 0.01)))
    loudness = np.full_like(timestamps, -20.0)
    frames = PitchResult(timestamps=timestamps, pitch_hz=pitch_hz, confidence=confidence, loudness_db=loudness)
    events = swift_f0_notes.find_events(frames)
    found = {found["pitch"]: found[LEVEL_KEY] for found in events}
    assert found == {69: USUAL_LEVEL, 64: -7}


def test_basic_pitch_gives_a_weak_onset_only_in_its_permissive_pass_with_its_level(pitch_engine):
    import transcribe_pitch
    from basic_pitch.constants import ANNOTATIONS_N_SEMITONES

    frames = 200
    onset = np.zeros((frames, ANNOTATIONS_N_SEMITONES), np.float32)
    note = np.zeros((frames, ANNOTATIONS_N_SEMITONES), np.float32)
    # A4 (column 48) with a clear onset, then a soft C5 (column 51): its onset at 0.4 (under the usual 0.5) and its
    # frames at 0.25 (under the usual 0.3, which the melodia pass follows without an onset), rising slowly (Basic Pitch
    # also infers onsets from a sudden rise of the frames).
    onset[20, 48], note[20:80, 48] = 0.9, 0.8
    onset[110:130, 51], note[110:170, 51] = 0.4, np.minimum(0.25, np.arange(60) * 0.02)
    contour = np.zeros((frames, ANNOTATIONS_N_SEMITONES * 3), np.float32)
    events = transcribe_pitch.find_events({"onset": onset, "note": note, "contour": contour})
    found = {found["pitch"]: found[LEVEL_KEY] for found in events}
    assert found == {69: USUAL_LEVEL, 72: -5}


def test_a_held_note_joined_from_a_usual_and_a_permissive_piece_keeps_the_surest_level():
    from zapada.transcription.held_notes import join_notes

    pieces = [{**event(60, 0.0, 1.0), "velocity": 70, LEVEL_KEY: -6}, {**event(60, 1.0, 2.0), "velocity": 80,
                                                                       LEVEL_KEY: USUAL_LEVEL}]
    (joined,) = join_notes(pieces, [(0, 1)])
    assert (joined["start"], joined["end"], joined[LEVEL_KEY], joined["pieces"]) == (0.0, 2.0, USUAL_LEVEL, 2)
