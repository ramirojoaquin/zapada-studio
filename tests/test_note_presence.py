"""Umbral de presencia (TRN-07): el detector de actividad por pista, la regla de sangrado y la etapa transcribe-track
con audio sintético (un tono con silencio, ruido de sangrado y el eco de la voz principal en los coros)."""
import io
import json
from pathlib import Path

import numpy as np
import soundfile

from test_track_transcription import RATE, FakeEngine, make_work, raw
from zapada import note_presence
from zapada.note_presence import (FRAME_SECONDS, LevelEnvelope, find_active_frames, gate_notes, is_bleed,
                                  levels_from_samples, read_level_envelope, reference_level)
from zapada.progress import ProgressReporter
from zapada.track_transcription import transcribe_track
from zapada.work import WorkPaths


def note(pitch: int, start: float, end: float) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": 80, "hand": None}


def envelope(*runs: tuple[float, int]) -> LevelEnvelope:
    """Un nivel por tramos: (dBFS, cuadros)."""
    return LevelEnvelope(np.concatenate([np.full(frames, level, np.float32) for level, frames in runs]))


def spans(mask: np.ndarray) -> list[tuple[int, int]]:
    return note_presence.frame_spans(mask)


# --- Detector -------------------------------------------------------------------------------------------------------

def test_levels_are_rms_in_dbfs_per_frame():
    hop = int(RATE * FRAME_SECONDS)
    samples = np.concatenate([np.full(hop, 0.1, np.float32), np.zeros(hop, np.float32), np.full(hop // 2, 1.0)])
    levels = levels_from_samples(samples, RATE)
    assert len(levels) == 2 and abs(levels[0] - (-20.0)) < 0.01 and levels[1] == note_presence.SILENCE_DBFS


def test_a_silent_track_has_no_reference_and_no_active_frame():
    silent = envelope((-120.0, 40), (-70.0, 40))
    assert reference_level(silent) is None and not find_active_frames(silent).any()


def test_the_opening_threshold_follows_the_track_own_level():
    loud = envelope((-20.0, 40), (-58.0, 40), (-20.0, 40))
    quiet = envelope((-45.0, 40), (-58.0, 40), (-45.0, 40))
    assert spans(find_active_frames(loud)) == [(0, 40), (80, 120)]
    assert spans(find_active_frames(quiet)) == [(0, 120)]


def test_hysteresis_keeps_a_span_open_until_the_level_drops_further():
    # Abre a -50 (-20 - 30) y cierra a -56: el tramo a -53 sigue abierto, el de -58 lo corta.
    track = envelope((-20.0, 40), (-53.0, 20), (-58.0, 20), (-53.0, 20))
    assert spans(find_active_frames(track)) == [(0, 60)]


def test_short_gaps_are_closed_and_short_spans_dropped():
    track = envelope((-20.0, 40), (-90.0, 4), (-20.0, 40), (-90.0, 40), (-20.0, 1), (-90.0, 40))
    assert spans(find_active_frames(track)) == [(0, 84)]


def test_a_track_buried_under_the_mix_is_not_active():
    track = envelope((-30.0, 40), (-30.0, 40))
    mix = envelope((-10.0, 40), (0.0, 40))
    assert spans(find_active_frames(track, mix)) == [(0, 40)]


def test_notes_outside_the_active_spans_are_dropped():
    track = envelope((-90.0, 20), (-20.0, 40), (-90.0, 40))
    result = gate_notes([note(60, 0.1, 0.5), note(62, 1.2, 1.6), note(64, 0.98, 1.02), note(65, 3.0, 4.0)], track)
    assert [entry["pitch"] for entry in result.notes] == [62, 64] and result.dropped_silent == 2


# --- Sangrado -------------------------------------------------------------------------------------------------------

def test_an_echo_of_the_source_well_below_it_is_bleed():
    choir, lead = envelope((-40.0, 40)), envelope((-15.0, 40))
    lead_notes = [note(60, 0.5, 1.5)]
    assert is_bleed(note(60, 0.6, 1.2), choir, lead_notes, lead)
    assert is_bleed(note(72, 0.6, 1.2), choir, lead_notes, lead)
    assert not is_bleed(note(64, 0.6, 1.2), choir, lead_notes, lead)
    assert not is_bleed(note(60, 1.6, 1.9), choir, lead_notes, lead)


def test_a_real_unison_close_to_the_source_level_is_not_bleed():
    choir, lead = envelope((-25.0, 40)), envelope((-15.0, 40))
    assert not is_bleed(note(60, 0.6, 1.2), choir, [note(60, 0.5, 1.5)], lead)


def test_gate_counts_silent_and_bleed_separately():
    choir, lead = envelope((-90.0, 10), (-40.0, 30)), envelope((-15.0, 40))
    result = gate_notes([note(60, 0.1, 0.4), note(60, 0.8, 1.2), note(64, 0.8, 1.2)], choir,
                        bleed_notes=[note(60, 0.5, 1.5)], bleed_envelope=lead)
    assert [entry["pitch"] for entry in result.notes] == [64]
    assert (result.dropped_silent, result.dropped_bleed) == (1, 1)


# --- Etapa con audio sintético ----------------------------------------------------------------------------------------

def tone(seconds: float, dbfs: float, frequency: float = 220.0) -> np.ndarray:
    return (np.sqrt(2) * 10 ** (dbfs / 20) * np.sin(2 * np.pi * frequency * np.arange(int(seconds * RATE)) / RATE))


def noise(seconds: float, dbfs: float) -> np.ndarray:
    return np.random.default_rng(7).normal(0.0, 10 ** (dbfs / 20), int(seconds * RATE))


def write_stem(path: Path, mono: np.ndarray) -> None:
    soundfile.write(str(path), np.stack([mono, mono], axis=1).astype(np.float32), RATE)


def test_a_tone_with_silence_and_bleed_noise_keeps_only_the_notes_where_it_sounds(tmp_path):
    paths = make_work(tmp_path / "obra", {"bass": -20.0}, seconds=6.0)
    # 1 s de silencio, 2 s de tono y 3 s del ruido que deja la separación de las otras pistas (-75 dBFS).
    bass = np.concatenate([np.zeros(RATE), tone(2.0, -20.0, 110.0), noise(3.0, -75.0)])
    write_stem(paths.stems_dir / "bass.flac", bass)
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    write_stem(paths.audio_file, bass + noise(6.0, -20.0))
    engine = FakeEngine([raw(40, 0.2, 0.6), raw(45, 1.5, 2.0), raw(43, 3.8, 4.4), raw(41, 5.0, 5.6)])
    entry = transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), engine)
    notes = json.loads(paths.notes_file("track-bass").read_text(encoding="utf-8"))["notes"]
    assert [entry_["pitch"] for entry_ in notes] == [45]
    assert entry["notes"] == 1 and entry["dropped_silent"] == 3 and entry["dropped_bleed"] == 0


def write_voices(paths: WorkPaths) -> None:
    lead = np.concatenate([np.zeros(RATE), tone(2.0, -15.0, 261.6), np.zeros(RATE)])
    choir = np.concatenate([np.zeros(RATE), tone(2.0, -40.0, 523.3), np.zeros(RATE)])
    write_stem(paths.stems_dir / "lead_vocals.flac", lead)
    write_stem(paths.stems_dir / "backing_vocals.flac", choir)
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    write_stem(paths.audio_file, lead + choir)


def test_backing_vocals_drop_the_echo_of_the_lead_once_the_lead_has_notes(tmp_path):
    paths = make_work(tmp_path / "obra", {"lead_vocals": -20.0, "backing_vocals": -40.0})
    write_voices(paths)
    reporter = ProgressReporter(io.StringIO())
    transcribe_track(paths.root, "lead_vocals", "tenor", reporter, FakeEngine([raw(60, 1.0, 3.0)]))
    choir_engine = FakeEngine([raw(72, 1.2, 2.0), raw(64, 2.0, 2.8)])
    entry = transcribe_track(paths.root, "backing_vocals", "choir", reporter, choir_engine)
    notes = json.loads(paths.notes_file("track-backing_vocals").read_text(encoding="utf-8"))["notes"]
    assert [entry_["pitch"] for entry_ in notes] == [64]
    assert (entry["dropped_silent"], entry["dropped_bleed"]) == (0, 1)


def test_without_lead_notes_the_backing_vocals_only_pass_the_level_gate(tmp_path):
    paths = make_work(tmp_path / "obra", {"lead_vocals": -20.0, "backing_vocals": -40.0})
    write_voices(paths)
    engine = FakeEngine([raw(72, 1.2, 2.0), raw(64, 2.0, 2.8)])
    entry = transcribe_track(paths.root, "backing_vocals", "choir", ProgressReporter(io.StringIO()), engine)
    assert entry["notes"] == 2 and entry["dropped_bleed"] == 0


def test_the_envelope_of_a_file_matches_the_one_of_its_samples(tmp_path):
    samples = np.concatenate([tone(12.5, -20.0), noise(3.0, -60.0)])
    write_stem(tmp_path / "pista.flac", samples)
    from_file = read_level_envelope(tmp_path / "pista.flac").levels
    from_samples = levels_from_samples(samples, RATE)
    assert len(from_file) == len(from_samples) and np.allclose(from_file, from_samples, atol=0.05)
