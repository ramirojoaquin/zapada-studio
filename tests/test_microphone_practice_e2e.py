"""Microphone in the practice end to end with real clicks (QtTest) and the fake input of
`fake_audio_input.py`: My voice turns on and sings in and out of tune, and the microphone service delays its
readings by the calibrated latency. No real microphone or player."""
from __future__ import annotations

import threading

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from PySide6.QtCore import QCoreApplication, QSettings, Qt
from PySide6.QtTest import QTest
from test_fingering_viewers_e2e import right_click

from zapada.app.player.input_services import MicrophoneService
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.app.viewers.viewer_catalog import find_instrument
from zapada.app.viewers.voice.voice_viewer import build_voice_notes
from zapada.app.work.work_view import WorkView
from zapada.audio import tuning
from zapada.audio.audio_input import AudioInput
from zapada.audio.playback_clock import PlaybackClock

SAMPLE_RATE = 48_000


def my_voice_points(voice) -> tuple[np.ndarray, np.ndarray]:
    return np.array(voice._my_voice_times), np.array(voice._my_voice_midis)


def sine(midi: float, seconds: float = 0.7) -> np.ndarray:
    elapsed = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.25 * np.sin(2 * np.pi * tuning.midi_to_frequency(midi) * elapsed)).astype(np.float32)


def silence(seconds: float = 0.4) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def wait_for_the_analysis(qtbot, microphone: MicrophoneService) -> None:
    """Waits until every block pushed so far is analyzed, then delivers the readings already posted to the UI thread."""
    qtbot.waitUntil(lambda: microphone._blocks.unfinished_tasks == 0, timeout=5000)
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
    qtbot.waitUntil(lambda: len(my_voice_points(voice)[0]) >= 4, timeout=5000)
    times, midis = my_voice_points(voice)
    _shown, cents = voice.my_voice_placement(times, midis)
    voiced = cents[~np.isnan(cents)]
    assert len(voiced) >= 3 and np.all(np.abs(voiced) <= 50)
    wait_for_the_analysis(qtbot, view.microphone)
    voice.clear_my_voice()
    stream.push(sine(64.8, 1.5))
    qtbot.waitUntil(lambda: len(my_voice_points(voice)[0]) >= 12, timeout=5000)
    times, midis = my_voice_points(voice)
    _shown, cents = voice.my_voice_placement(times, midis)
    voiced = cents[~np.isnan(cents)]
    # The first readings of an attempt mix the end of the previous one: the last ones count.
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
    assert len(my_voice_points(view.stage.voice)[0]) == 0
    view.stage.voice_options.my_voice_button.setChecked(False)
    assert backend.running_streams == 0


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
