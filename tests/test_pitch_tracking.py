"""Note segmentation of the pitch tracker: search band, notes to events, per-frame curve and, with
engines/pitch installed, the real SwiftF0 over synthetic notes (tied, with vibrato, soft, out of range)."""
import io

import numpy as np
import pytest
import soundfile

from zapada.progress import ProgressReporter
from zapada.runtime import engines
from zapada.transcription import track_transcription
from zapada.transcription.pitch_tracking import (
    DYNAMIC_RANGE_DB,
    INPUT_PEAK,
    MIN_AMPLITUDE,
    NOTE_VOICING_THRESHOLD,
    VOICED_CONFIDENCE,
    build_frame_curve,
    midi_to_hz,
    normalize_peak,
    notes_to_events,
    search_band,
    shift_voicing,
)
from zapada.transcription.track_transcription import EngineRequest

RATE = 44100
FRAME = 0.016
HAS_PITCH_ENGINE = engines.ENGINES["pitch"].is_available()


# --- Pure logic ----------------------------------------------------------------------------------------------------

def test_the_search_band_is_the_sheet_range_with_half_a_semitone_of_margin():
    low, high = search_band(48, 72, 46.875, 2093.75)
    assert low == pytest.approx(midi_to_hz(47.5)) and high == pytest.approx(midi_to_hz(72.5))


def test_the_search_band_stays_inside_the_model_and_a_sheet_without_range_uses_all_of_it():
    assert search_band(None, None, 46.875, 2093.75) == (46.875, 2093.75)
    assert search_band(23, 108, 46.875, 2093.75) == (46.875, 2093.75)


def test_notes_become_events_with_the_nearest_midi_pitch():
    timestamps = np.arange(0, 1.0, FRAME)
    loudness = np.full(len(timestamps), -20.0)
    events = notes_to_events([(0.1, 0.4, 220.0), (0.4, 0.8, 440.0 * 2 ** (0.49 / 12))], timestamps, loudness)
    assert [(event["pitch"], event["start"], event["end"]) for event in events] == [(57, 0.1, 0.4), (69, 0.4, 0.8)]


def test_the_amplitude_follows_the_level_of_each_note_against_the_loudest():
    timestamps = np.arange(0, 1.5, FRAME)
    loudness = np.where(timestamps < 0.5, -10.0, np.where(timestamps < 1.0, -10.0 - DYNAMIC_RANGE_DB / 2, -90.0))
    events = notes_to_events([(0.0, 0.5, 220.0), (0.5, 1.0, 220.0), (1.0, 1.5, 220.0), (1.6, 1.7, 220.0)],
                             timestamps, loudness)
    assert [event["amplitude"] for event in events] == [1.0, 0.5, round(MIN_AMPLITUDE, 4), round(MIN_AMPLITUDE, 4)]


def test_no_notes_give_no_events():
    assert notes_to_events([], np.zeros(0), np.zeros(0)) == []


def test_the_curve_has_one_point_per_frame_and_no_voice_below_the_confidence():
    timestamps = np.arange(4) * FRAME
    curve = build_frame_curve(timestamps, np.array([220.0, 220.0 * 2 ** (0.3 / 12), 0.0, 440.0]),
                              np.array([0.9, 0.6, 0.9, 0.4]), FRAME)
    assert curve == {"start": 0.0, "step": FRAME, "midi": [57.0, 57.3, None, None]}
    assert build_frame_curve(np.zeros(0), np.zeros(0), np.zeros(0), FRAME) == {"start": 0.0, "step": FRAME, "midi": []}



def test_the_notes_take_frames_with_less_confidence_than_the_voice_curve():
    """The notes enter from 0.3 confidence (a separated, soft track); the voice curve stays at 0.5."""
    assert NOTE_VOICING_THRESHOLD == 0.3 and VOICED_CONFIDENCE == 0.5


def test_shifting_the_voicing_puts_the_note_threshold_where_swift_f0_segments():
    confidence = np.array([0.0, 0.1, 0.25, 0.3, 0.35, 0.5, 0.9, 1.0])
    shifted = shift_voicing(confidence)
    assert shifted[3] == pytest.approx(0.5)
    assert list(shifted[[2, 4]] > 0.5) == [False, True]
    assert shifted[0] == 0.0 and np.all(np.diff(shifted) > 0) and shifted[-1] <= 1.0
    assert shift_voicing(confidence, threshold=0.5) == pytest.approx(np.clip(confidence, 0, 1 - 1e-4))


def test_normalizing_puts_the_peak_at_the_input_level_and_leaves_silence_as_is():
    """A low track goes up with its peak at -1 dBFS without changing shape; a high one goes down the same; a silent one
    stays the same."""
    quiet = np.array([0.0, 0.05, -0.1, 0.02], dtype=np.float32)
    raised = normalize_peak(quiet)
    assert raised.dtype == np.float32
    assert float(np.max(np.abs(raised))) == pytest.approx(INPUT_PEAK, rel=1e-6)
    assert raised == pytest.approx(quiet * (INPUT_PEAK / 0.1), rel=1e-6)
    assert float(np.max(np.abs(normalize_peak(quiet * 20)))) == pytest.approx(INPUT_PEAK, rel=1e-6)
    mute = np.zeros(4, dtype=np.float32)
    assert normalize_peak(mute) is mute and len(normalize_peak(np.zeros(0, dtype=np.float32))) == 0

# --- Real SwiftF0 ----------------------------------------------------------------------------------------------

def harmonic_tone(frequency: float, seconds: float, level_db: float = 0.0, vibrato_cents: float = 0.0) -> np.ndarray:
    """A tone with 5 harmonics, like an instrument, with optional 5.5 Hz vibrato."""
    t = np.arange(int(seconds * RATE)) / RATE
    instantaneous = frequency * 2 ** (vibrato_cents / 1200 * np.sin(2 * np.pi * 5.5 * t))
    phase = 2 * np.pi * np.cumsum(instantaneous) / RATE
    return 0.2 * 10 ** (level_db / 20) * sum(np.sin(harmonic * phase) / harmonic for harmonic in range(1, 6))


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * RATE))


def run_swift_f0(tmp_path, signal: np.ndarray, low: int, high: int, has_curve: bool = False) -> dict:
    audio = tmp_path / "pista.flac"
    soundfile.write(str(audio), signal.astype(np.float32), RATE)
    request = EngineRequest("swift-f0", audio, tmp_path / "out.json", low, high, has_curve)
    return track_transcription.run_note_engine(request, ProgressReporter(io.StringIO()))


@pytest.mark.skipif(not HAS_PITCH_ENGINE, reason="engines/pitch is not installed")
def test_swift_f0_splits_tied_notes_keeps_a_vibrato_as_one_note_and_follows_the_level(tmp_path):
    signal = np.concatenate([silence(0.3), harmonic_tone(220.0, 0.8), harmonic_tone(261.63, 0.8, level_db=-20.0),
                             silence(0.4), harmonic_tone(329.63, 1.2, vibrato_cents=30.0), silence(0.5)])
    payload = run_swift_f0(tmp_path, signal, 45, 69, has_curve=True)
    assert payload["engine"] == "swift-f0" and payload["engine_version"] == "0.3.0"
    events = payload["events"]
    assert [event["pitch"] for event in events] == [57, 60, 64]
    assert [event["start"] for event in events] == pytest.approx([0.3, 1.1, 2.3], abs=0.03)
    assert [event["end"] for event in events] == pytest.approx([1.1, 1.9, 3.5], abs=0.03)
    assert events[1]["amplitude"] == pytest.approx(0.5, abs=0.05) and events[0]["amplitude"] > 0.95
    curve = payload["pitch_curve"]
    assert curve["step"] == FRAME
    voiced = [value for value in curve["midi"] if value is not None]
    assert min(voiced) == pytest.approx(57.0, abs=0.2) and max(voiced) == pytest.approx(64.3, abs=0.2)


@pytest.mark.skipif(not HAS_PITCH_ENGINE, reason="engines/pitch is not installed")
def test_swift_f0_only_looks_for_the_pitch_inside_the_sheet_range(tmp_path):
    """An A3 with the sheet of a bass (28 to 63) comes out as A3; with a sheet that starts higher it does not come out
    as A3."""
    signal = np.concatenate([silence(0.2), harmonic_tone(220.0, 1.0), silence(0.3)])
    assert [event["pitch"] for event in run_swift_f0(tmp_path, signal, 28, 63)["events"]] == [57]
    assert 57 not in [event["pitch"] for event in run_swift_f0(tmp_path, signal, 60, 84)["events"]]


@pytest.mark.skipif(not HAS_PITCH_ENGINE, reason="engines/pitch is not installed")
def test_swift_f0_gives_no_notes_in_silence(tmp_path):
    assert run_swift_f0(tmp_path, silence(1.0), 45, 69)["events"] == []


@pytest.mark.skipif(not HAS_PITCH_ENGINE, reason="engines/pitch is not installed")
def test_swift_f0_keeps_a_note_with_little_confidence_and_gives_none_in_noise(tmp_path):
    """A B3 without harmonics: SwiftF0 tracks its pitch well but with confidence 0.44, below its 0.5, like the
    cello of a rock piece; with the 0.5 threshold it gives no notes and with the notes threshold it comes out whole.
    White noise gives no notes."""
    signal = np.concatenate([silence(0.3), 0.2 * np.sin(2 * np.pi * 246.94 * np.arange(RATE) / RATE), silence(0.3)])
    events = run_swift_f0(tmp_path, signal, 36, 81)["events"]
    assert [event["pitch"] for event in events] == [59]
    assert events[0]["end"] - events[0]["start"] > 0.9
    noise = np.random.default_rng(7).normal(0.0, 0.05, 2 * RATE)
    assert run_swift_f0(tmp_path, noise, 36, 81)["events"] == []


@pytest.mark.skipif(not HAS_PITCH_ENGINE, reason="engines/pitch is not installed")
def test_swift_f0_gives_the_same_notes_for_a_quiet_track_as_for_a_loud_one(tmp_path):
    """The SwiftF0 confidence drops with the input level: a track separated at -40 dB lost the soft notes. With the
    track brought to its peak before the model, the same phrase at -40 dB gives the same notes as at full level."""
    phrase = np.concatenate([silence(0.3), harmonic_tone(220.0, 0.6), harmonic_tone(246.94, 0.6, level_db=-24.0),
                             harmonic_tone(261.63, 0.6, level_db=-30.0), silence(0.3)])
    loud = run_swift_f0(tmp_path, phrase, 45, 69)["events"]
    quiet = run_swift_f0(tmp_path, phrase * 10 ** (-40 / 20), 45, 69)["events"]
    assert [event["pitch"] for event in loud] == [57, 59, 60]
    assert [event["pitch"] for event in quiet] == [57, 59, 60]
    assert [event["start"] for event in quiet] == pytest.approx([event["start"] for event in loud], abs=0.02)
