"""Microphone in the practice (COMP-05) end to end with real clicks (QtTest) and the fake input of
`fake_audio_input.py`: My voice turns on and sings in and out of tune, and the wait mode with the microphone advances
with the expected note and keeps waiting with a wrong one. No real microphone or player."""
from __future__ import annotations

import threading

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from PySide6.QtCore import QCoreApplication, QSettings, Qt
from PySide6.QtTest import QTest
from test_fingering_viewers_e2e import right_click
from test_wait_session import KEYBOARD_PORT, NOTES, FakeBackend, FakeController

from zapada.app.player.input_services import MicrophoneService, MidiService
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.app.viewers.note_index import HAND_RIGHT, HandNoteIndex
from zapada.app.viewers.viewer_catalog import find_instrument
from zapada.app.viewers.voice.voice_viewer import build_voice_notes
from zapada.app.work.wait_mode import HandChoice
from zapada.app.work.wait_panel import WaitPanel
from zapada.app.work.wait_session import INPUT_MIDI, INPUT_VOICE, WaitSession
from zapada.app.work.work_view import WorkView
from zapada.audio import tuning
from zapada.audio.audio_input import AudioInput
from zapada.audio.midi_io import AUTO_PORT
from zapada.audio.playback_clock import PlaybackClock

SAMPLE_RATE = 48_000


def sine(midi: float, seconds: float = 0.7) -> np.ndarray:
    elapsed = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.25 * np.sin(2 * np.pi * tuning.midi_to_frequency(midi) * elapsed)).astype(np.float32)


def silence(seconds: float = 0.4) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def wait_for_the_analysis(qtbot, microphone: MicrophoneService) -> None:
    """Waits until every block pushed so far is analyzed, then delivers the readings already posted to the UI thread."""
    qtbot.waitUntil(microphone.is_idle, timeout=5000)
    QCoreApplication.processEvents()


@pytest.fixture
def backend():
    return FakeInputBackend(SAMPLE_RATE)


def left_click(widget) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)


def make_work_view(qtbot, tmp_path, backend) -> WorkView:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = WorkView(JobQueue(), settings, audio_input=AudioInput(backend))
    qtbot.addWidget(view)
    view.resize(1280, 800)
    view.show()
    return view


def test_my_voice_with_clicks_draws_what_is_sung_in_and_out_of_tune_and_releases_the_microphone(
        qtbot, tmp_path, backend):
    view = make_work_view(qtbot, tmp_path, backend)
    voice = view.stage.voice
    voice.set_voice(build_voice_notes(np.array([-50.0]), np.array([100.0]), np.array([64]), find_instrument("tenor")),
                    None)
    # Without mpv the clock of the work stops by itself: My voice and the microphone look at an own clock that plays.
    playing_clock = PlaybackClock()
    playing_clock.jump(10.0)
    playing_clock.set_playing(True)
    view.song_viewers.clock = view.microphone.clock = playing_clock
    button = view.stage.voice_options.my_voice_button
    assert backend.running_streams == 0
    left_click(button)
    assert button.isChecked() and voice.is_my_voice_visible and backend.running_streams == 1
    stream = backend.active_stream
    stream.push(sine(64.1))
    qtbot.waitUntil(lambda: len(voice.my_voice_points()[0]) >= 4, timeout=5000)
    times, midis = voice.my_voice_points()
    _shown, cents = voice.my_voice_placement(times, midis)
    voiced = cents[~np.isnan(cents)]
    assert len(voiced) >= 3 and np.all(np.abs(voiced) <= 50)
    wait_for_the_analysis(qtbot, view.microphone)
    voice.clear_my_voice()
    stream.push(sine(64.8, 1.5))
    qtbot.waitUntil(lambda: len(voice.my_voice_points()[0]) >= 12, timeout=5000)
    times, midis = voice.my_voice_points()
    _shown, cents = voice.my_voice_placement(times, midis)
    voiced = cents[~np.isnan(cents)]
    # The first readings of a take mix the end of the previous one: the last ones count.
    assert len(voiced) >= 5 and np.all(np.abs(voiced[-3:]) > 50)
    right_click(button)
    assert not button.isChecked() and not voice.is_my_voice_visible
    assert backend.running_streams == 0


def test_my_voice_with_the_clock_stopped_does_not_draw(qtbot, tmp_path, backend):
    view = make_work_view(qtbot, tmp_path, backend)
    view.song_viewers.clock = PlaybackClock()
    left_click(view.stage.voice_options.my_voice_button)
    backend.active_stream.push(sine(64.0))
    wait_for_the_analysis(qtbot, view.microphone)
    assert len(view.stage.voice.my_voice_points()[0]) == 0
    view.stage.voice_options.my_voice_button.setChecked(False)
    assert backend.running_streams == 0


class MicrophoneScene:
    """The wait mode with the fake microphone: the real panel, the real service and a fake player."""

    def __init__(self, backend: FakeInputBackend, qtbot) -> None:
        self.controller = FakeController()
        self.midi = MidiService(lambda: FakeBackend([KEYBOARD_PORT], []))
        self.midi.configure(AUTO_PORT, "")
        self.clock = PlaybackClock()
        self.clock.set_playing(True)
        self.microphone = MicrophoneService(AudioInput(backend), self.clock, lambda: 0.0)
        self.session = WaitSession(self.controller, self.midi, microphone=self.microphone)
        self.session.set_notes(HandNoteIndex(NOTES))
        self.session.set_hand_choice(HandChoice.RIGHT)
        self.panel = WaitPanel(self.session)
        qtbot.addWidget(self.panel)
        self.panel.show()
        self.backend = backend

    def sing(self, midi: float, qtbot) -> None:
        """Delivers the take a few blocks at a time and waits for the analysis to empty its queue before going on: so no
        block is dropped by the load of the machine and the result does not depend on the speed of the analysis
        thread."""
        stream = self.backend.active_stream
        samples = np.concatenate([silence(), sine(midi), silence()])
        step = stream._block_frames * 8
        for start in range(0, len(samples), step):
            stream.push(samples[start:start + step])
            wait_for_the_analysis(qtbot, self.microphone)


@pytest.fixture
def mic_scene(qtbot, backend):
    scene = MicrophoneScene(backend, qtbot)
    yield scene
    scene.session.set_enabled(False)


def choose_microphone(scene: MicrophoneScene) -> None:
    combo = scene.panel.source_combo
    combo.setCurrentIndex(combo.findData(INPUT_VOICE))
    assert scene.session.input_source == INPUT_VOICE


def test_the_wait_with_the_microphone_advances_with_the_tuned_note_and_stays_with_the_wrong_one(qtbot, mic_scene):
    choose_microphone(mic_scene)
    left_click(mic_scene.panel.toggle_button)
    assert mic_scene.session.is_enabled and mic_scene.backend.running_streams == 1
    mic_scene.controller.play_to(1.0)
    assert mic_scene.session.is_waiting and mic_scene.session.tracker.expected_pitches() == {60: HAND_RIGHT}
    mic_scene.controller.log.clear()
    mic_scene.sing(62.0, qtbot)
    qtbot.waitUntil(lambda: mic_scene.session.stats().hand(HAND_RIGHT).wrong == 1, timeout=5000)
    assert mic_scene.session.is_waiting and "resume" not in mic_scene.controller.log
    mic_scene.sing(60.2, qtbot)
    qtbot.waitUntil(lambda: "resume" in mic_scene.controller.log, timeout=5000)
    assert not mic_scene.session.is_waiting
    stats = mic_scene.session.stats().hand(HAND_RIGHT)
    assert (stats.hits, stats.wrong) == (1, 1)


def test_a_block_that_fails_to_analyze_does_not_stop_the_listening(qtbot, mic_scene, monkeypatch, caplog):
    detector = mic_scene.microphone._detector
    real_detect = detector.detect
    failures = []

    def detect_failing_once(*arguments):
        if not failures:
            failures.append(1)
            raise ValueError("math domain error")
        return real_detect(*arguments)

    monkeypatch.setattr(detector, "detect", detect_failing_once)
    choose_microphone(mic_scene)
    left_click(mic_scene.panel.toggle_button)
    mic_scene.controller.play_to(1.0)
    mic_scene.controller.log.clear()
    with caplog.at_level("ERROR"):
        mic_scene.sing(60.2, qtbot)
    qtbot.waitUntil(lambda: "resume" in mic_scene.controller.log, timeout=5000)
    assert failures and "Could not analyze a microphone block" in caplog.text


def test_the_wait_with_the_microphone_accepts_another_octave_and_rejects_seventy_cents(qtbot, mic_scene):
    choose_microphone(mic_scene)
    mic_scene.session.set_enabled(True)
    mic_scene.controller.play_to(1.0)
    mic_scene.sing(60.7 - 12, qtbot)
    qtbot.waitUntil(lambda: mic_scene.session.stats().hand(HAND_RIGHT).wrong == 1, timeout=5000)
    assert mic_scene.session.is_waiting
    mic_scene.sing(60.0 - 12 + 0.3, qtbot)
    qtbot.waitUntil(lambda: not mic_scene.session.is_waiting, timeout=5000)
    assert mic_scene.session.stats().hand(HAND_RIGHT).hits == 1


def test_with_the_midi_keyboard_the_wait_is_unchanged_and_the_microphone_does_not_open(qtbot, mic_scene):
    assert mic_scene.session.input_source == INPUT_MIDI
    mic_scene.session.set_enabled(True)
    assert mic_scene.backend.running_streams == 0
    mic_scene.session.set_enabled(False)


def test_the_microphone_is_shared_by_my_voice_and_the_wait_and_released_at_the_end(qtbot, mic_scene):
    choose_microphone(mic_scene)
    mic_scene.session.set_enabled(True)
    assert mic_scene.microphone.acquire("voice")
    assert mic_scene.backend.running_streams == 1
    mic_scene.session.set_enabled(False)
    assert mic_scene.backend.running_streams == 1
    mic_scene.microphone.release("voice")
    assert mic_scene.backend.running_streams == 0


def test_right_click_on_the_input_goes_back_to_the_midi_keyboard(qtbot, mic_scene):
    choose_microphone(mic_scene)
    right_click(mic_scene.panel.source_combo)
    assert mic_scene.session.input_source == INPUT_MIDI


def test_the_acoustic_piano_detects_the_expected_note_by_blocks(qtbot, mic_scene):
    combo = mic_scene.panel.source_combo
    combo.setCurrentIndex(2)
    mic_scene.session.set_enabled(True)
    mic_scene.controller.play_to(1.0)
    chord = sine(60.0, 1.0) + 0.5 * sine(72.0, 1.0)
    mic_scene.backend.active_stream.push(np.concatenate([silence(), chord, silence()]))
    qtbot.waitUntil(lambda: not mic_scene.session.is_waiting, timeout=5000)
    assert mic_scene.session.stats().hand(HAND_RIGHT).hits == 1


def test_the_calibrated_latency_is_read_only_in_the_ui_thread_and_moves_the_reading_back(qtbot, backend):
    reading_threads = []

    def latency_seconds() -> float:
        reading_threads.append(threading.current_thread())
        return 0.5

    clock = PlaybackClock()
    late = MicrophoneService(AudioInput(backend), clock, latency_seconds)
    pitches = []
    late.pitch_received.connect(pitches.append)
    assert late.acquire("test")
    try:
        backend.active_stream.push(np.concatenate([sine(64.0), silence()]))
        qtbot.waitUntil(lambda: len(pitches) >= 3, timeout=5000)
    finally:
        late.release("test")
    assert reading_threads and set(reading_threads) == {threading.main_thread()}
    assert all(pitch.time < clock.now() - 0.4 for pitch in pitches)
