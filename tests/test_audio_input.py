import math

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from fake_sound_library import FakeSoundLibrary

from zapada.audio import audio_input as audio_input_module
from zapada.audio import latency_calibration, tuning
from zapada.audio.audio_input import AudioInput
from zapada.audio.output_devices import OutputSettings
from zapada.errors import CodedError

SAMPLE_RATE = 48_000


def sine(frequency_hz: float, seconds: float = 0.25, amplitude: float = 0.3) -> np.ndarray:
    time = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return (amplitude * np.sin(2 * np.pi * frequency_hz * time)).astype(np.float32)


@pytest.mark.parametrize("base_hz", [82.41, 110.0, 440.0, 1000.0])
@pytest.mark.parametrize("offset_cents", [-30, 0, 12])
def test_detector_reads_cents_within_2(base_hz, offset_cents):
    frequency = base_hz * 2 ** (offset_cents / 1200)
    reading = tuning.PitchDetector().detect(sine(frequency), SAMPLE_RATE)
    assert reading is not None
    assert abs(1200 * math.log2(reading.frequency_hz / frequency)) < 2.0
    expected_note, expected_cents = tuning.nearest_note(frequency)
    assert reading.midi_note == expected_note
    assert reading.cents == pytest.approx(expected_cents, abs=2.0)


def test_detector_reads_note_cents_of_a_string_like_tone():
    frequency = 110.0 * 2 ** (-20 / 1200)
    time = np.arange(int(SAMPLE_RATE * 0.25)) / SAMPLE_RATE
    tone = sum(0.2 / order * np.sin(2 * np.pi * frequency * order * time) for order in range(1, 6))
    reading = tuning.PitchDetector().detect(tone.astype(np.float32), SAMPLE_RATE)
    assert reading is not None and reading.midi_note == 45
    assert reading.cents == pytest.approx(-20.0, abs=2.0)


def test_detector_ignores_silence_and_noise_floor():
    detector = tuning.PitchDetector()
    assert detector.detect(np.zeros(12_000, dtype=np.float32), SAMPLE_RATE) is None
    quiet = np.random.default_rng(0).normal(0, 1e-4, 12_000).astype(np.float32)
    assert detector.detect(quiet, SAMPLE_RATE) is None


def test_reference_changes_the_nearest_note_cents():
    note, cents = tuning.nearest_note(432.0, reference_hz=432.0)
    assert note == 69 and abs(cents) < 0.01
    note, cents = tuning.nearest_note(432.0)
    assert note == 69 and cents == pytest.approx(-31.77, abs=0.05)


def test_note_name():
    assert tuning.note_name(69) == "A4" and tuning.note_name(40) == "E2"


@pytest.mark.parametrize("delay_ms", [0.0, 23.4, 87.65, 140.0])
def test_calibration_measures_injected_delay_within_2_ms(delay_ms):
    audio_input = AudioInput(FakeInputBackend(loopback_delay_ms=delay_ms))
    assert latency_calibration.calibrate_input_latency(audio_input) == pytest.approx(delay_ms, abs=2.0)


def test_calibration_fails_when_nothing_is_heard():
    with pytest.raises(CodedError) as caught:
        latency_calibration.measure_latency_ms(np.zeros(SAMPLE_RATE * 4, dtype=np.float32))
    assert caught.value.info.code == "latency-not-heard"


def test_audio_input_keeps_a_single_stream_and_closes_with_last_listener():
    backend = FakeInputBackend()
    audio_input = AudioInput(backend)
    received_first, received_second = [], []

    def first(block, rate):
        received_first.append(len(block))

    def second(block, rate):
        received_second.append(len(block))

    audio_input.subscribe(first)
    audio_input.subscribe(second)
    assert backend.running_streams == 1
    backend.active_stream.push(np.zeros(2048, dtype=np.float32))
    assert received_first == received_second == [1024, 1024]
    audio_input.unsubscribe(first)
    assert backend.running_streams == 1
    audio_input.unsubscribe(second)
    assert backend.running_streams == 0


def test_select_device_reopens_and_loopback_restores_stream():
    backend = FakeInputBackend()
    audio_input = AudioInput(backend)
    audio_input.subscribe(lambda block, rate: None)
    audio_input.select_device("Other microphone fake")
    assert backend.running_streams == 1 and backend.active_stream.device_name == "Other microphone fake"
    audio_input.record_loopback(np.zeros(100, dtype=np.float32), SAMPLE_RATE)
    assert backend.running_streams == 1


class FailingOpenBackend(FakeInputBackend):
    """Opens only the devices in `working`; any other raises like a missing or busy device."""

    def __init__(self, working: set[str]) -> None:
        super().__init__()
        self.working = working

    def open_stream(self, device_name, block_frames, on_block):
        if device_name not in self.working:
            raise CodedError("audio-input-device-failed", f"{device_name} is busy")
        return super().open_stream(device_name, block_frames, on_block)


def test_a_failed_device_change_keeps_the_previous_device_name_and_its_stream():
    backend = FailingOpenBackend({"Microphone fake"})
    audio_input = AudioInput(backend, "Microphone fake")
    audio_input.subscribe(lambda block, rate: None)
    with pytest.raises(CodedError):
        audio_input.select_device("Other microphone fake")
    assert audio_input.device_name == "Microphone fake"
    assert audio_input.is_open and backend.active_stream.device_name == "Microphone fake"


def test_a_failed_reopen_after_loopback_does_not_hide_the_measurement(monkeypatch):
    backend = FakeInputBackend()
    audio_input = AudioInput(backend)
    audio_input.subscribe(lambda block, rate: None)

    def fail_to_open(*_arguments):
        raise CodedError("audio-input-device-failed", "unplugged")

    monkeypatch.setattr(backend, "open_stream", fail_to_open)
    recorded = audio_input.record_loopback(np.zeros(100, dtype=np.float32), SAMPLE_RATE)
    assert len(recorded) == 100 and not audio_input.is_open


def test_a_port_audio_error_while_stopping_a_stream_is_logged_not_raised(monkeypatch, caplog):
    class PortAudioFailure(Exception):
        pass

    class BrokenStream:
        def stop(self):
            raise PortAudioFailure("device unplugged")

        def close(self):
            raise PortAudioFailure("device unplugged")

    monkeypatch.setattr(audio_input_module, "sounddevice_error", lambda: PortAudioFailure)
    audio_input_module._SoundDeviceStream(BrokenStream(), 48_000).stop()
    assert "device unplugged" in caplog.text


@pytest.mark.parametrize(("tone_hz", "coarse_hz"), [(83.4346, 99.1962), (100.0, 119.0)])
def test_a_coarse_pitch_beside_the_tone_refines_near_itself_and_never_runs_away(tone_hz, coarse_hz):
    """The partials searched around the coarse pitch hold no peak, only the slope of the real tone: the bin on the
    slope is not a maximum, and interpolating it as one threw the frequency semitones away, even below zero."""
    times = np.arange(2048) / SAMPLE_RATE
    window = (np.sin(2 * np.pi * tone_hz * times) + 0.3 * np.sin(2 * np.pi * 2.01 * tone_hz * times)).astype(np.float32)
    refined = tuning.measure_fundamental(window, SAMPLE_RATE, coarse_hz)
    assert refined is None or (refined > 0 and abs(1200 * math.log2(refined / coarse_hz)) < 200)


def test_the_loopback_calibration_plays_through_the_chosen_output():
    """The click train goes out where everything else sounds (Settings > Audio), so the round trip is that output's."""
    library = FakeSoundLibrary()
    played = []

    def playrec(signal, device, **_options):
        played.append(device)
        return np.zeros((len(signal), 1), dtype=np.float32)

    library.PortAudioError = RuntimeError
    library.playrec = playrec
    backend = audio_input_module.SoundDeviceBackend()
    backend._library = lambda: library
    signal = np.zeros(100, dtype=np.float32)
    backend.record_loopback("Microphone", signal, SAMPLE_RATE, OutputSettings("ALSA", "HDMI", 1024))
    backend.record_loopback("Microphone", signal, SAMPLE_RATE, OutputSettings())
    assert played == [("Microphone", 1), ("Microphone", None)]
    with pytest.raises(CodedError) as caught:
        backend.record_loopback("Microphone", signal, SAMPLE_RATE, OutputSettings("ALSA", "Unplugged", 0))
    assert caught.value.info.code == "audio-input-device-failed"


def test_the_calibration_passes_the_chosen_output_to_the_backend():
    backend = FakeInputBackend()
    chosen = OutputSettings("JACK Audio Connection Kit", "system", 2048)
    latency_calibration.calibrate_input_latency(AudioInput(backend), chosen)
    assert backend.loopback_outputs == [chosen]
