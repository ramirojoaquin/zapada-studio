"""Saxophone suggestion by timbre and register: the brightness of the notes of the track (harmonic centroid) against
the brightness each saxophone has at that point of its range (zapada.audio.note_brightness, woodwind.timbre_scores)."""
from pathlib import Path

import numpy as np
import soundfile
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.winds.fingering_lines import WOODWIND_VIEWER, resolve_instrument
from zapada.app.viewers.winds.fingering_viewers import FingeringViewers
from zapada.audio.note_brightness import harmonic_centroid, measure_note_brightness, read_note_brightness
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.catalog import load_catalog
from zapada.instruments.woodwind import expected_brightness, suggest_saxophones, timbre_scores

SAMPLE_RATE = 44100
NOTE_SECONDS = 0.5
# C4 to G4: the four saxophones play the whole melody without shifting an octave, the register alone cannot tell them.
SHARED_MELODY = (60, 62, 64, 65, 67)


def saxophones():
    catalog = load_catalog()
    return [catalog.get(identifier) for identifier in ("soprano-sax", "alto-sax", "tenor-sax", "baritone-sax")]


def harmonic_tone(midi: int, centroid: float) -> np.ndarray:
    """A steady tone of 12 harmonics whose powers fall geometrically so their harmonic centroid is `centroid`."""
    numbers = np.arange(1, 13)
    low, high = 0.01, 0.999
    for _ in range(60):
        ratio = (low + high) / 2
        powers = ratio ** (numbers - 1)
        if (powers * numbers).sum() / powers.sum() < centroid:
            low = ratio
        else:
            high = ratio
    time = np.arange(int(NOTE_SECONDS * SAMPLE_RATE)) / SAMPLE_RATE
    fundamental = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    tone = sum(np.sqrt(power) * np.sin(2 * np.pi * number * fundamental * time)
               for number, power in zip(numbers, powers, strict=True))
    return 0.2 * tone / np.abs(tone).max()


def write_melody(path: Path, centroids: dict[int, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The shared melody, one note after the other, each with its harmonic centroid; returns its notes."""
    audio = np.concatenate([harmonic_tone(midi, centroids[midi]) for midi in SHARED_MELODY])
    soundfile.write(path, audio, SAMPLE_RATE)
    starts = np.arange(len(SHARED_MELODY)) * NOTE_SECONDS
    return starts, starts + NOTE_SECONDS, np.array(SHARED_MELODY, dtype=np.int32)


def sounding_like(identifier: str) -> dict[int, float]:
    """The brightness that saxophone has on each note of the melody."""
    saxophone = next(candidate for candidate in saxophones() if candidate.id == identifier)
    return {midi: expected_brightness(saxophone, midi) for midi in SHARED_MELODY}


def test_the_harmonic_centroid_reads_the_balance_of_the_harmonics():
    assert abs(harmonic_centroid(harmonic_tone(64, 1.5), SAMPLE_RATE, 64) - 1.5) < 0.1
    assert abs(harmonic_centroid(harmonic_tone(64, 3.2), SAMPLE_RATE, 64) - 3.2) < 0.15
    assert np.isnan(harmonic_centroid(np.zeros(SAMPLE_RATE), SAMPLE_RATE, 64))
    assert np.isnan(harmonic_centroid(np.zeros(100), SAMPLE_RATE, 64))


def test_a_saxophone_is_brighter_low_in_its_range():
    alto = saxophones()[1]
    assert expected_brightness(alto, alto.range_low) > expected_brightness(alto, alto.range_high) + 1.5


def test_the_register_alone_does_not_tell_the_saxophones_apart_on_a_shared_melody():
    suggestions = suggest_saxophones(SHARED_MELODY, saxophones())
    assert {suggestion.score for suggestion in suggestions} == {1.0}


def test_an_alto_like_and_a_tenor_like_timbre_change_the_suggestion(tmp_path):
    for identifier in ("alto-sax", "tenor-sax"):
        audio_file = tmp_path / f"{identifier}.flac"
        starts, ends, pitches = write_melody(audio_file, sounding_like(identifier))
        measured_pitches, centroids = measure_note_brightness(audio_file, starts, ends, pitches)
        assert list(measured_pitches) == list(SHARED_MELODY)
        scores = timbre_scores(measured_pitches, centroids, saxophones())
        suggestions = suggest_saxophones(SHARED_MELODY, saxophones(), scores.__getitem__)
        assert suggestions[0].instrument_id == identifier, (identifier, scores)


def test_the_woodwind_viewer_suggests_by_the_timbre_of_the_track(tmp_path):
    audio_file = tmp_path / "winds.flac"
    starts, ends, pitches = write_melody(audio_file, sounding_like("tenor-sax"))
    melody = np.array(SHARED_MELODY)
    resolved = resolve_instrument(WOODWIND_VIEWER, "saxophone", "", melody,
                                  lambda: read_note_brightness(audio_file, starts, ends, pitches))
    assert resolved.instrument.id == "tenor-sax"
    assert resolved.is_suggested and resolved.is_timbre_heard
    by_register = resolve_instrument(WOODWIND_VIEWER, "saxophone", "", melody)
    assert by_register.is_suggested and not by_register.is_timbre_heard


def test_a_track_without_audio_goes_by_register(tmp_path):
    assert read_note_brightness(None, np.zeros(1), np.ones(1), np.array([60])) is None
    assert read_note_brightness(tmp_path / "missing.flac", np.zeros(1), np.ones(1), np.array([60])) is None
    broken = tmp_path / "broken.flac"
    broken.write_bytes(b"not audio")
    assert read_note_brightness(broken, np.zeros(1), np.ones(1), np.array([60])) is None
    silent = tmp_path / "silent.flac"
    soundfile.write(silent, np.zeros(SAMPLE_RATE), SAMPLE_RATE)
    assert read_note_brightness(silent, np.zeros(1), np.ones(1), np.array([60])) is None


def test_the_timbre_is_not_read_when_the_instrument_was_chosen():
    def fail():
        raise AssertionError("the track should not be read")

    chosen = resolve_instrument(WOODWIND_VIEWER, "saxophone", "alto-sax", np.array(SHARED_MELODY), fail)
    assert chosen.instrument.id == "alto-sax" and not chosen.is_suggested


def test_the_notice_says_when_the_suggestion_heard_the_timbre(tmp_path):
    QApplication.instance() or QApplication([])
    audio_file = tmp_path / "winds.flac"
    starts, ends, pitches = write_melody(audio_file, sounding_like("alto-sax"))
    notes = HandNoteIndex([{"pitch": int(pitch), "start": float(start), "end": float(end), "velocity": 90,
                            "hand": "R"} for start, end, pitch in zip(starts, ends, pitches, strict=True)])
    viewers = FingeringViewers(PlaybackClock())
    viewers.apply(WOODWIND_VIEWER, notes, "saxophone", 0, theme.ACCENT, audio_file=audio_file)
    assert viewers.context(WOODWIND_VIEWER).instrument.id == "alto-sax"
    assert viewers.notice(WOODWIND_VIEWER).startswith("Alto saxophone suggested by timbre and register")
    viewers.apply(WOODWIND_VIEWER, notes, "saxophone", 0, theme.ACCENT)
    assert viewers.notice(WOODWIND_VIEWER).startswith("Alto saxophone suggested by register")
