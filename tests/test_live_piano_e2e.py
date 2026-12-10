"""Live piano inside the work view, with real clicks on the what-is-heard and speed buttons. The synthesizer and the
audio output are fake and the piano host runs in a thread (the same code as in its process, with the same Pipe):
nothing sounds and no device is opened."""
from __future__ import annotations

import json
import multiprocessing
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.settings import AppSettings
from zapada.app.work import work_loader
from zapada.audio.live_piano_host import serve_piano
from zapada.errors import CodedError

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="hace falta ffmpeg")


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


class SilentSynth:
    def __init__(self) -> None:
        self.notes_on: list[int] = []
        self.is_closed = False

    def send_note_on(self, _delay: int, note: int, _velocity: int) -> None:
        self.notes_on.append(note)

    def send_note_off(self, _delay: int, _note: int) -> None:
        pass

    def send_cc(self, _delay: int, _controller: int, _value: int) -> None:
        pass

    def render_block(self, _channels, _frames: int) -> None:
        pass

    def close(self) -> None:
        self.is_closed = True


class NullOutput:
    """Fake output: keeps the render function so the test calls it as the audio thread would."""

    instances: list[NullOutput] = []

    def __init__(self, render, sample_rate: int, block_frames: int) -> None:
        self.render = render
        self.block_frames = block_frames
        self.latency = 0.01
        self.scheduling = "normal"
        self.blocks = self.underflows = 0
        self.is_running = False
        NullOutput.instances.append(self)

    def start(self) -> None:
        self.is_running = True

    def stop(self) -> None:
        self.is_running = False


def make_midi_work(root: Path, has_audio: bool) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    document = {"title": "Obra midi", "duration": 3.0, "kind": "midi", "proxy": "", "original": "Video/original.mid"}
    (transcription / "obra.json").write_text(json.dumps(document), encoding="utf-8")
    notes = [{"start": index * 0.25, "end": index * 0.25 + 0.2, "pitch": 60 + index, "velocity": 64, "hand": None}
             for index in range(8)]
    (transcription / "midi" / "midi.notes.json").write_text(
        json.dumps({"version": 1, "notes": notes, "pedal": []}), encoding="utf-8")
    if has_audio:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                        str(transcription / "audio.wav")], check=True)
    return root


def start_in_thread(loader):
    """The piano host in a test thread, with the fake synthesizer and NullOutput."""

    def start():
        app_end, piano_end = multiprocessing.Pipe()
        thread = threading.Thread(target=serve_piano, args=(piano_end, os.getppid(), loader, NullOutput), daemon=True)
        thread.start()
        return app_end, thread.join

    return start


def make_view(qtbot, tmp_path, loader):
    from zapada.app.player.live_piano import LivePiano
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    widget = WorkView(JobQueue(), settings,
                      live_piano_factory=lambda clock, parent: LivePiano(clock, parent, start_in_thread(loader)))
    qtbot.addWidget(widget)
    widget.resize(1280, 800)
    widget.show()
    return widget


@pytest.fixture
def synth():
    NullOutput.instances.clear()
    return SilentSynth()


@needs_ffmpeg
def test_midi_and_speed_with_clicks_play_the_live_piano(qtbot, tmp_path, synth):
    view = make_view(qtbot, tmp_path, lambda: synth)
    try:
        view.live_piano.start_loading()
        qtbot.waitUntil(view.live_piano.is_ready, timeout=5000)
        view.open_work(make_midi_work(tmp_path / "obra", has_audio=True))
        qtbot.waitUntil(lambda: view.live_piano.events is not None and len(view.live_piano.events) == 16,
                        timeout=15000)
        controller, piano = view.controller, view.live_piano
        # A MIDI work has no recording: even in "Original" the live piano sounds and mpv stays silent.
        assert piano.is_active and piano.gain > 0
        assert controller.player.volume == 0
        qtbot.waitUntil(lambda: bool(NullOutput.instances) and NullOutput.instances[-1].is_running, timeout=5000)

        listening = view.transport.listening
        QTest.mouseClick(listening.button("midi"), Qt.MouseButton.LeftButton)
        assert controller.listening_mode.value == "midi"
        assert view.renderer.is_busy() is False
        assert piano.is_active and piano.gain == pytest.approx(
            (controller.volume_percent / 100) ** 3 * 2.5)

        QTest.mouseClick(view.transport.speed_control.minus_button, Qt.MouseButton.LeftButton)
        QTest.mouseClick(view.transport.speed_control.minus_button, Qt.MouseButton.LeftButton)
        assert controller.speed_percent == 90
        assert controller.clock.speed == pytest.approx(0.9)

        QTest.mouseClick(view.transport.volume.mute_button, Qt.MouseButton.LeftButton)
        assert piano.gain == 0.0
        QTest.mouseClick(view.transport.volume.mute_button, Qt.MouseButton.LeftButton)
        assert piano.gain > 0

        # The audio thread (here, the test) plays the clock's notes: with play, the first note sounds.
        output = NullOutput.instances[-1]
        assert output.is_running
        controller.clock.jump(0.0)
        controller.clock.set_playing(True)
        buffer = np.zeros((output.block_frames, 2), dtype=np.float32)

        def render_block() -> bool:
            output.render(buffer, time.monotonic())
            return bool(synth.notes_on)

        # The clock state arrives through the Pipe: the host thread adopts it at once. With a loaded machine, the first
        # block may be heard a few notes later (the work's notes go from 60 to 67, every 0.25 s).
        qtbot.waitUntil(render_block, timeout=5000)
        assert synth.notes_on[0] in range(60, 68)
    finally:
        view.shutdown()
    assert synth.is_closed


@needs_ffmpeg
def test_a_midi_work_without_wav_sounds_with_the_live_piano_over_silence(qtbot, tmp_path, synth):
    view = make_view(qtbot, tmp_path, lambda: synth)
    messages: list[str] = []
    view.message_posted.connect(messages.append)
    try:
        view.live_piano.start_loading()
        qtbot.waitUntil(view.live_piano.is_ready, timeout=5000)
        view.open_work(make_midi_work(tmp_path / "obra", has_audio=False))
        qtbot.waitUntil(lambda: view.live_piano.events is not None, timeout=15000)
        assert view.controller.is_silent_source()
        assert view.controller.clock.duration == pytest.approx(3.0)
        assert not any("no rendered audio" in message for message in messages)
        assert view.live_piano.is_active
    finally:
        view.shutdown()


def test_if_the_live_piano_fails_it_says_so_once_and_the_wav_goes_on(qtbot, tmp_path):
    def missing():
        raise CodedError("live-piano-library-missing")

    view = make_view(qtbot, tmp_path, missing)
    messages: list[str] = []
    view.message_posted.connect(messages.append)
    try:
        view.live_piano.start_loading()
        qtbot.waitUntil(lambda: view.live_piano.error is not None, timeout=5000)
        assert len([message for message in messages if "libsfizz" in message]) == 1
        assert not view.controller.is_live_piano_ready()
        assert view.controller.listening_gains() == (1.0, 0.0)
    finally:
        view.shutdown()
