"""Automatic engine choice (zapada.transcription.engine_choice): each engine's notes scored against synthetic tracks,
the tie-break of the family's prior, the stage keeping the best engine, the person's engine winning over it and the
sensitivity reaching the engine's own thresholds."""
from __future__ import annotations

import io

import numpy as np
import pytest
from test_note_choices import bass_work
from test_track_transcription import FakeEngine, raw

from zapada.progress import ProgressReporter
from zapada.transcription.engine_choice import TIE_MARGIN, ScoreWeights, analyze_track, choose_engine, score_engine
from zapada.transcription.note_choices import apply_note_choice
from zapada.transcription.note_presence import SPECTRUM_RATE
from zapada.transcription.track_notes import (
    ENGINE_CHOICE_AUTOMATIC,
    ENGINE_CHOICE_USER,
    engine_choice_of,
    read_tracks_manifest,
    record_track,
)
from zapada.transcription.track_transcription import transcribe_track

MELODY = (60, 62, 64, 65, 67, 65, 64, 62)
NOTE_SECONDS = 0.4
GAP_SECONDS = 0.1
FIRST_SECONDS = 0.5


def tone(pitch: int, seconds: float, level: float = 0.2) -> np.ndarray:
    """A tone with 4 harmonics and a 10 ms attack and release, like a played note."""
    t = np.arange(int(seconds * SPECTRUM_RATE)) / SPECTRUM_RATE
    frequency = 440.0 * 2 ** ((pitch - 69) / 12)
    wave = sum(np.sin(2 * np.pi * frequency * harmonic * t) / harmonic for harmonic in range(1, 5))
    ramp = np.minimum(1.0, np.minimum(t, t[-1] - t) / 0.01)
    return (level * wave * ramp).astype(np.float32)


def render(notes: list[dict], seconds: float) -> np.ndarray:
    samples = np.zeros(int(seconds * SPECTRUM_RATE), np.float32)
    for note in notes:
        start = int(note["start"] * SPECTRUM_RATE)
        played = tone(note["pitch"], note["end"] - note["start"])
        samples[start:start + len(played)] += played
    return samples


def melody_notes(pitches=MELODY, shift: int = 0) -> list[dict]:
    step = NOTE_SECONDS + GAP_SECONDS
    return [{"pitch": pitch + shift, "start": FIRST_SECONDS + index * step,
             "end": FIRST_SECONDS + index * step + NOTE_SECONDS} for index, pitch in enumerate(pitches)]


@pytest.fixture(scope="module")
def melody_reference():
    """A clean monophonic melody of 8 notes, then 1.5 s of silence."""
    notes = melody_notes()
    return notes, analyze_track(render(notes, 6.0), None, "woodwind", True, 55, 80)


def test_the_engine_that_misses_notes_loses_even_against_the_prior(melody_reference):
    notes, reference = melody_reference
    complete = score_engine(notes, reference)
    missing = score_engine(notes[::2], reference)
    assert complete.coverage > 0.9 and 0.4 < missing.coverage < 0.6
    assert complete.score > missing.score + 0.1
    assert choose_engine({"missing": missing.score, "complete": complete.score}, ("missing", "complete")) == "complete"


def test_notes_with_the_wrong_pitch_neither_cover_the_melody_nor_match_its_pitch(melody_reference):
    notes, reference = melody_reference
    right, wrong = score_engine(notes, reference), score_engine(melody_notes(shift=2), reference)
    assert right.pitch_precision > 0.9 and wrong.pitch_precision < 0.1 and wrong.coverage < 0.1
    assert right.score > wrong.score + 0.4


# Every measure weighing, to see each one move the score (the calibrated WEIGHTS give some of them 0).
EVERY_MEASURE = ScoreWeights(coverage=0.3, pitch_precision=0.2, onset_f1=0.2, spectral_support=0.3, silence=1.0)


def test_notes_where_the_track_is_silent_are_subtracted(melody_reference):
    notes, reference = melody_reference
    ghost_notes = notes + [{"pitch": 72, "start": 4.8 + index * 0.3, "end": 5.0 + index * 0.3} for index in range(3)]
    clean = score_engine(notes, reference, EVERY_MEASURE)
    ghosts = score_engine(ghost_notes, reference, EVERY_MEASURE)
    assert clean.silence == 0.0 and ghosts.silence > 0.1
    assert clean.score - ghosts.score >= EVERY_MEASURE.silence * ghosts.silence - 1e-9
    assert score_engine(ghost_notes, reference).score <= score_engine(notes, reference).score


def test_a_repeated_note_merged_into_one_long_note_loses_its_onsets():
    repeated = [{"pitch": 64, "start": 0.5 + index * 0.25, "end": 0.5 + index * 0.25 + 0.2} for index in range(8)]
    reference = analyze_track(render(repeated, 3.5), None, "bowed", True, 55, 90)
    cut = score_engine(repeated, reference, EVERY_MEASURE)
    merged = score_engine([{"pitch": 64, "start": 0.5, "end": repeated[-1]["end"]}], reference, EVERY_MEASURE)
    assert cut.onset_recall > 0.8 and merged.onset_recall < 0.3
    assert cut.score > merged.score


def test_a_polyphonic_track_scores_the_engine_that_misses_a_voice_lower():
    chords = [{"pitch": pitch, "start": 0.5, "end": 1.5} for pitch in (60, 64, 67)] + \
             [{"pitch": pitch, "start": 1.7, "end": 2.7} for pitch in (65, 69, 72)]
    reference = analyze_track(render(chords, 3.5), None, "guitar", False)
    assert not reference.is_monophonic
    full = score_engine(chords, reference)
    missing = score_engine([note for note in chords if note["pitch"] not in (64, 69)], reference)
    assert full.coverage > missing.coverage and full.score > missing.score


def test_no_notes_or_a_silent_track_score_nothing_without_failing():
    silent = analyze_track(np.zeros(2 * SPECTRUM_RATE, np.float32), None, "voice", True, 48, 72)
    assert score_engine([], silent).score == 0.0
    assert score_engine([{"pitch": 60, "start": 0.2, "end": 0.6}], silent).silence == 1.0


def test_the_prior_wins_only_a_tie_within_the_margin():
    prior = ("yourmt3", "swift-f0", "basic-pitch")
    assert choose_engine({"yourmt3": 0.80, "basic-pitch": 0.80 + TIE_MARGIN / 2}, prior) == "yourmt3"
    assert choose_engine({"yourmt3": 0.60, "basic-pitch": 0.84, "swift-f0": 0.83}, prior) == \
        ("swift-f0" if TIE_MARGIN >= 0.84 - 0.83 else "basic-pitch")
    assert choose_engine({"yourmt3": 0.61, "basic-pitch": 0.84}, prior) == "basic-pitch"
    # An engine outside the family's list (one the person asked for) only wins outright.
    assert choose_engine({"transkun": 0.84, "basic-pitch": 0.84}, prior) == "basic-pitch"
    assert choose_engine({"transkun": 0.95, "basic-pitch": 0.84}, prior) == "transkun"
    with pytest.raises(ValueError):
        choose_engine({}, prior)


# --- The stage: the best engine, the person's engine and the sensitivity -------------------------------------------

# The bass of test_note_choices.bass_work plays A2 (45) from 1 s to 4 s.
FULL_BASS = [raw(45, 1.0, 3.95)]
SHORT_BASS = [raw(45, 1.0, 1.6)]


def transcribe_bass(paths, swift_f0_events: list[dict], basic_pitch_events: list[dict],
                    engine: str | None = None) -> dict:
    fake = FakeEngine(swift_f0_events, events_by_engine={"basic-pitch": basic_pitch_events})
    return transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), fake, engine)


def test_the_stage_keeps_the_engine_whose_notes_cover_the_track_over_the_familys_prior(tmp_path):
    paths = bass_work(tmp_path)
    entry = transcribe_bass(paths, SHORT_BASS, FULL_BASS)
    assert entry["recommended_engine"] == entry["engine"] == "basic-pitch"
    assert entry["engine_choice"] == "automatic"
    scores = entry["engine_scores"]
    assert scores["basic-pitch"]["coverage"] > scores["swift-f0"]["coverage"]
    assert scores["basic-pitch"]["score"] > scores["swift-f0"]["score"] + TIE_MARGIN
    assert read_tracks_manifest(paths)["tracks"]["bass"] == entry


def test_the_persons_engine_wins_over_the_automatic_choice_and_survives_transcribing_again(tmp_path):
    paths = bass_work(tmp_path)
    transcribe_bass(paths, SHORT_BASS, FULL_BASS)
    apply_note_choice(paths, "bass", "swift-f0", 0, ENGINE_CHOICE_USER)
    entry = transcribe_bass(paths, SHORT_BASS, FULL_BASS)
    assert entry["engine"] == "swift-f0" and entry["engine_choice"] == "user"
    assert entry["recommended_engine"] == "basic-pitch"
    # Going back to the automatic choice: the next transcription follows the scores again.
    apply_note_choice(paths, "bass", "basic-pitch", 0, ENGINE_CHOICE_AUTOMATIC)
    entry = transcribe_bass(paths, FULL_BASS, SHORT_BASS)
    assert entry["engine"] == entry["recommended_engine"] == "swift-f0" and entry["engine_choice"] == "automatic"


def test_an_engine_asked_for_by_name_is_the_persons_and_is_scored_with_the_earlier_ones(tmp_path):
    paths = bass_work(tmp_path)
    transcribe_bass(paths, SHORT_BASS, FULL_BASS)
    entry = transcribe_bass(paths, SHORT_BASS, SHORT_BASS, engine="swift-f0")
    assert entry["engine"] == "swift-f0" and entry["engine_choice"] == "user"
    assert set(entry["engine_scores"]) == {"swift-f0", "basic-pitch"}
    assert entry["recommended_engine"] == "basic-pitch"


def test_a_higher_sensitivity_shows_the_notes_only_the_engines_permissive_pass_gave(tmp_path):
    paths = bass_work(tmp_path)
    loose = {**raw(45, 3.0, 3.8), "level": -4}
    entry = transcribe_bass(paths, [raw(45, 1.2, 2.5), loose], [raw(45, 1.2, 2.5), loose])
    assert entry["notes"] == 1 and entry["dropped_engine"] == 1
    assert apply_note_choice(paths, "bass", entry["engine"], 3)["notes"] == 1
    entry = apply_note_choice(paths, "bass", entry["engine"], 4)
    assert entry["notes"] == 2 and entry["dropped_engine"] == 0


def test_an_engine_chosen_before_the_automatic_choice_existed_stays_the_persons(tmp_path):
    """An entry of an earlier version has no `engine_choice`: an active engine other than the recommended one could
    only be the person's, and transcribing again keeps it."""
    paths = bass_work(tmp_path)
    transcribe_bass(paths, SHORT_BASS, FULL_BASS)
    entry = read_tracks_manifest(paths)["tracks"]["bass"]
    old = {key: value for key, value in entry.items() if key not in ("engine_choice", "engine_scores")}
    record_track(paths, "bass", {**old, "engine": "swift-f0", "recommended_engine": "basic-pitch"})
    assert engine_choice_of(read_tracks_manifest(paths)["tracks"]["bass"]) == ENGINE_CHOICE_USER
    entry = transcribe_bass(paths, SHORT_BASS, FULL_BASS)
    assert entry["engine"] == "swift-f0" and entry["engine_choice"] == "user"
    assert engine_choice_of({"engine": "basic-pitch", "recommended_engine": "basic-pitch"}) == ENGINE_CHOICE_AUTOMATIC
