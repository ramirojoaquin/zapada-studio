"""Presence threshold: the active spans with the local threshold, the bleed in the harmonic bands, the
noise tests of each note and the transcribe-track stage with synthetic audio."""
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
import soundfile
from curated_work import write_curation
from presence_gate import gate_notes
from test_track_transcription import RATE, FakeEngine, make_work, raw

from zapada.progress import ProgressReporter
from zapada.transcription import note_presence
from zapada.transcription.note_presence import (
    FRAME_SECONDS,
    SPECTRUM_RATE,
    analyze_samples,
    find_active_frames,
    frame_spans,
    levels_from_samples,
    read_levels,
)
from zapada.transcription.track_transcription import transcribe_track
from zapada.works.work import WorkPaths


def note(pitch: int, start: float, end: float) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": 80, "hand": None}


def frames(seconds: float) -> int:
    return round(seconds / FRAME_SECONDS)


def levels(*runs: tuple[float, float]) -> np.ndarray:
    """A level per span: (dBFS, seconds)."""
    return np.concatenate([np.full(frames(seconds), level, np.float32) for level, seconds in runs])


def spans_in_seconds(mask: np.ndarray) -> list[tuple[float, float]]:
    return [(round(start * FRAME_SECONDS, 1), round(end * FRAME_SECONDS, 1)) for start, end in frame_spans(mask)]


def played(pitch: int, seconds: float, dbfs: float, rate: int = SPECTRUM_RATE) -> np.ndarray:
    """A note with 4 decreasing harmonics, at the requested RMS level."""
    t = np.arange(int(seconds * rate)) / rate
    frequency = 440.0 * 2 ** ((pitch - 69) / 12)
    signal = sum(np.sin(2 * np.pi * frequency * harmonic * t) / harmonic for harmonic in range(1, 5))
    return signal * 10 ** (dbfs / 20) / np.sqrt(np.mean(signal ** 2))


def silence(seconds: float, rate: int = SPECTRUM_RATE) -> np.ndarray:
    return np.zeros(int(seconds * rate))


def noise(seconds: float, dbfs: float, rate: int = SPECTRUM_RATE, seed: int = 7) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, 10 ** (dbfs / 20), int(seconds * rate))


# --- Active spans -------------------------------------------------------------------------------------------------

def test_levels_are_rms_in_dbfs_per_frame():
    hop = note_presence.HOP
    samples = np.concatenate([np.full(hop, 0.1, np.float32), np.zeros(hop, np.float32), np.full(hop // 2, 1.0)])
    result = levels_from_samples(samples)
    assert len(result) == 2 and abs(result[0] - (-20.0)) < 0.01 and result[1] == note_presence.SILENCE_DBFS


def test_a_silent_track_has_no_active_frame():
    assert not find_active_frames(levels((-120.0, 2.0), (-70.0, 2.0))).any()


def test_a_soft_passage_far_from_a_loud_one_stays_active():
    # A global threshold (the track peak minus 30 dB) would leave out the soft passage: the local one measures it
    # against itself.
    track = levels((-15.0, 10.0), (-120.0, 5.0), (-50.0, 10.0))
    assert spans_in_seconds(find_active_frames(track)) == [(0.0, 10.0), (15.0, 25.0)]


def test_the_threshold_follows_the_local_level():
    # At -57 dBFS: inside a loud passage it is the tail of something else, in a soft one it is the track playing.
    loud = levels((-12.0, 3.0), (-57.0, 1.0), (-12.0, 3.0))
    soft = levels((-40.0, 3.0), (-57.0, 1.0), (-40.0, 3.0))
    assert spans_in_seconds(find_active_frames(loud)) == [(0.0, 3.0), (4.0, 7.0)]
    assert spans_in_seconds(find_active_frames(soft)) == [(0.0, 7.0)]


def test_a_noise_floor_above_the_absolute_floor_is_not_active():
    # The separation noise at -50 dBFS, with the track sounding at -15 at times (the floor term does not go past the
    # envelope minus FLOOR_CAP_DB).
    track = levels((-50.0, 4.0), (-15.0, 1.0), (-50.0, 4.0), (-15.0, 1.0), (-50.0, 4.0))
    assert spans_in_seconds(find_active_frames(track)) == [(4.0, 5.0), (9.0, 10.0)]


def test_hysteresis_keeps_a_span_open_until_the_level_drops_further():
    opening = note_presence.frame_thresholds(levels((-20.0, 6.0)))[0]
    track = levels((-20.0, 2.0), (opening - 3, 1.0), (opening - 9, 1.0), (opening - 3, 1.0))
    assert spans_in_seconds(find_active_frames(track)) == [(0.0, 3.0)]


def hysteresis_frame_by_frame(track: np.ndarray, opening: np.ndarray) -> np.ndarray:
    """The hysteresis walked one frame at a time: what apply_hysteresis has to give."""
    active = np.zeros(len(track), dtype=bool)
    is_open = False
    for index, level in enumerate(track):
        is_open = level >= (opening[index] - note_presence.HYSTERESIS_DB if is_open else opening[index])
        active[index] = is_open
    return active


def test_hysteresis_matches_walking_frame_by_frame():
    generator = np.random.default_rng(3)
    for _ in range(20):
        track = generator.normal(-40.0, 8.0, 3000).astype(np.float32)
        track[generator.integers(0, 3000, 30)] = np.nan
        opening = generator.normal(-40.0, 3.0, 3000).astype(np.float32)
        assert np.array_equal(note_presence.apply_hysteresis(track, opening), hysteresis_frame_by_frame(track, opening))
    empty = np.zeros(0, dtype=np.float32)
    assert len(note_presence.apply_hysteresis(empty, empty)) == 0


def test_active_seconds_add_up_each_frame_in_order():
    generator = np.random.default_rng(5)
    active = generator.random(2000) > 0.4
    for _ in range(200):
        start = float(generator.uniform(-1.0, 45.0))
        end = start + float(generator.uniform(0.0, 3.0))
        expected = 0.0
        first, last = max(0, int(start / FRAME_SECONDS)), min(len(active), int(np.ceil(end / FRAME_SECONDS)))
        for index in np.flatnonzero(active[first:last]) + first:
            expected += max(0.0, min(end, (index + 1) * FRAME_SECONDS) - max(start, index * FRAME_SECONDS))
        assert note_presence.active_seconds_over(active, start, end) == expected


def test_short_gaps_are_closed_and_short_spans_dropped():
    track = levels((-20.0, 1.0), (-120.0, 0.1), (-20.0, 1.0), (-120.0, 1.0), (-20.0, 0.05), (-120.0, 1.0))
    assert spans_in_seconds(find_active_frames(track)) == [(0.0, 2.1)]


def test_a_track_buried_under_the_mix_is_not_active():
    track = levels((-30.0, 1.0), (-30.0, 1.0))
    mix = levels((-10.0, 1.0), (0.0, 1.0))
    assert spans_in_seconds(find_active_frames(track, mix)) == [(0.0, 1.0)]


# --- Note tests ---------------------------------------------------------------------------------------------

def test_notes_outside_the_active_spans_are_dropped():
    track = analyze_samples(np.concatenate([silence(1.0), played(57, 2.0, -20.0), silence(2.0)]))
    result = gate_notes([note(57, 0.1, 0.6), note(57, 1.2, 2.5), note(57, 3.5, 4.5)], track)
    assert [entry["start"] for entry in result.notes] == [1.2] and result.dropped_silent == 2


def test_broadband_noise_gives_no_notes():
    track = analyze_samples(noise(4.0, -20.0))
    result = gate_notes([note(pitch, 0.5, 1.5) for pitch in (40, 52, 57, 64, 76)], track)
    assert result.notes == [] and result.dropped_noise == 5 and result.dropped_silent == 0


def test_a_note_without_energy_in_its_harmonics_is_noise():
    track = analyze_samples(played(57, 3.0, -20.0))
    result = gate_notes([note(57, 0.5, 2.5), note(59, 0.5, 2.5)], track)
    assert [entry["pitch"] for entry in result.notes] == [57] and result.dropped_noise == 1


def test_the_soft_notes_of_a_track_with_a_loud_passage_are_kept():
    track = analyze_samples(np.concatenate([played(57, 8.0, -15.0), silence(4.0), played(60, 8.0, -50.0)]))
    result = gate_notes([note(57, 1.0, 2.0), note(57, 6.0, 7.0), note(60, 13.0, 14.0), note(60, 18.0, 19.0)], track)
    assert len(result.notes) == 4


def test_an_echo_of_the_lead_25_db_below_is_bleed_and_a_different_pitch_is_not():
    lead = played(60, 4.0, -15.0)
    choir = lead * 10 ** (-25 / 20) + np.concatenate([silence(2.0), played(64, 2.0, -20.0)])
    result = gate_notes([note(60, 0.5, 1.5), note(64, 2.5, 3.5)], analyze_samples(choir),
                        source=analyze_samples(lead))
    assert [entry["pitch"] for entry in result.notes] == [64] and result.dropped_bleed == 1


def test_a_real_unison_close_to_the_lead_level_is_not_bleed():
    lead = played(60, 3.0, -15.0)
    result = gate_notes([note(60, 0.5, 2.5)], analyze_samples(played(60, 3.0, -22.0)), source=analyze_samples(lead))
    assert len(result.notes) == 1 and result.dropped_bleed == 0


# --- Stage with synthetic audio
# ----------------------------------------------------------------------------------------

def write_stem(path: Path, mono: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(path), np.stack([mono, mono], axis=1).astype(np.float32), RATE)


def test_a_bass_with_silence_and_separation_noise_keeps_only_the_notes_it_plays(tmp_path):
    # A guitar plays too: a bass alone would be a solo instrument, read from the mix.
    paths = make_work(tmp_path / "work", {"bass": -20.0, "guitar": -20.0}, seconds=8.0)
    # 1 s of silence, 3 s of A 1, 4 s of the noise that the separation of the other tracks leaves (-40 dBFS).
    bass = np.concatenate([silence(1.0, RATE), played(45, 3.0, -20.0, RATE), noise(4.0, -40.0, RATE)])
    write_stem(paths.stems_dir / "bass.flac", bass)
    write_stem(paths.audio_file, bass + noise(8.0, -20.0, RATE, seed=3))
    engine = FakeEngine([raw(40, 0.2, 0.6), raw(45, 1.5, 2.5), raw(43, 5.0, 5.6), raw(41, 6.5, 7.2)])
    entry = transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), engine)
    notes = json.loads(paths.notes_file("track-bass").read_text(encoding="utf-8"))["notes"]
    assert [entry_["pitch"] for entry_ in notes] == [45]
    assert (entry["dropped_silent"], entry["dropped_bleed"], entry["dropped_noise"]) == (1, 0, 2)


def write_voices(paths: WorkPaths) -> None:
    lead = np.concatenate([silence(1.0, RATE), played(60, 2.0, -15.0, RATE), silence(1.0, RATE)])
    choir = lead * 10 ** (-25 / 20) + np.concatenate([silence(2.0, RATE), played(64, 1.0, -22.0, RATE),
                                                       silence(1.0, RATE)])
    write_stem(paths.stems_dir / "lead_vocals.flac", lead)
    write_stem(paths.stems_dir / "backing_vocals.flac", choir)
    write_stem(paths.audio_file, lead + choir)


def test_backing_vocals_drop_the_echo_of_the_lead(tmp_path):
    paths = make_work(tmp_path / "work", {"lead_vocals": -20.0, "backing_vocals": -30.0})
    write_voices(paths)
    engine = FakeEngine([raw(60, 1.1, 1.8), raw(64, 2.1, 2.9)])
    entry = transcribe_track(paths.root, "backing_vocals", "choir", ProgressReporter(io.StringIO()), engine)
    notes = json.loads(paths.notes_file("track-backing_vocals").read_text(encoding="utf-8"))["notes"]
    assert [entry_["pitch"] for entry_ in notes] == [64]
    assert (entry["dropped_silent"], entry["dropped_bleed"], entry["dropped_noise"]) == (0, 1, 0)


def test_a_curated_unit_drops_what_its_mother_holds_far_louder(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    write_curation(paths, seconds=4.0, with_question=False)
    # Others has a strong organ (C 4) and the sax (E 4); the sax unit brings the organ 30 dB lower.
    organ, saxophone = played(60, 4.0, -10.0, RATE), np.concatenate([silence(2.0, RATE), played(64, 2.0, -20.0, RATE)])
    write_stem(paths.stems_dir / "other.flac", organ + saxophone)
    write_stem(paths.stems_dir / "heads" / "other" / "saxophone.flac", organ * 10 ** (-30 / 20) + saxophone)
    engine = FakeEngine([raw(60, 0.5, 1.5), raw(64, 2.5, 3.5)])
    entry = transcribe_track(paths.root, "other/saxophone", "alto-sax", ProgressReporter(io.StringIO()), engine)
    assert entry["notes"] == 1 and entry["dropped_bleed"] == 1


def test_the_levels_of_a_file_match_the_ones_of_its_samples(tmp_path):
    samples = np.concatenate([played(57, 12.5, -20.0), noise(3.0, -60.0)]).astype(np.float32)
    soundfile.write(str(tmp_path / "track.flac"), samples, SPECTRUM_RATE)
    from_file = read_levels(tmp_path / "track.flac")
    from_samples = levels_from_samples(samples)
    assert len(from_file) == len(from_samples) and np.allclose(from_file, from_samples, atol=0.05)


def test_shared_reads_read_each_file_once_even_from_several_threads(tmp_path):
    path = tmp_path / "mix.flac"
    path.write_bytes(b"first")
    calls = []
    started = threading.Event()

    def slow_read(source: Path) -> bytes:
        calls.append(source)
        started.wait(1.0)
        return source.read_bytes()

    shared = note_presence.SharedReads()
    with ThreadPoolExecutor(4) as pool:
        results = [pool.submit(shared.read, path, slow_read) for _ in range(4)]
        started.set()
        assert [result.result() for result in results] == [b"first"] * 4
    assert len(calls) == 1
    path.write_bytes(b"second, longer")
    assert shared.read(path, slow_read) == b"second, longer" and len(calls) == 2


def test_a_failed_shared_read_is_raised_and_tried_again(tmp_path):
    path = tmp_path / "mix.flac"
    path.write_bytes(b"audio")
    attempts = []

    def failing_once(source: Path) -> bytes:
        attempts.append(source)
        if len(attempts) == 1:
            raise OSError("unreadable")
        return source.read_bytes()

    shared = note_presence.SharedReads()
    with pytest.raises(OSError, match="unreadable"):
        shared.read(path, failing_once)
    assert shared.read(path, failing_once) == b"audio" and len(attempts) == 2
