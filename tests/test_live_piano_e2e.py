"""Piano en vivo dentro de la vista de la obra, con clics reales en los botones de qué se escucha y de velocidad. El
sintetizador y la salida de audio son falsos y el host del piano corre en un hilo (el mismo código que en su proceso,
con el mismo Pipe): no suena nada y no se abre ningún dispositivo."""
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

from zapada.app import work_loader
from zapada.app.settings import AppSettings
from zapada.errors import CodedError
from zapada.live_piano_host import serve_piano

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
    """Salida falsa: guarda la función de render para que la prueba la llame como lo haría el hilo de audio."""

    instances: list["NullOutput"] = []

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
    """El host del piano en un hilo de la prueba, con el sintetizador falso y NullOutput."""

    def start():
        app_end, piano_end = multiprocessing.Pipe()
        thread = threading.Thread(target=serve_piano, args=(piano_end, os.getppid(), loader, NullOutput), daemon=True)
        thread.start()
        return app_end, thread.join

    return start


def make_view(qtbot, tmp_path, loader):
    from zapada.app.jobs import JobQueue
    from zapada.app.live_piano import LivePiano
    from zapada.app.work_view import WorkView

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
def test_midi_y_velocidad_con_clics_tocan_el_piano_en_vivo(qtbot, tmp_path, synth):
    view = make_view(qtbot, tmp_path, lambda: synth)
    try:
        view.live_piano.start_loading()
        qtbot.waitUntil(view.live_piano.is_ready, timeout=5000)
        view.open_work(make_midi_work(tmp_path / "obra", has_audio=True))
        qtbot.waitUntil(lambda: view.live_piano.events is not None and len(view.live_piano.events) == 16,
                        timeout=15000)
        controller, piano = view.controller, view.live_piano
        # Una obra MIDI no tiene grabación: aun en "Original" suena el piano en vivo y mpv queda en silencio.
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

        # El hilo de audio (acá, la prueba) toca las notas del reloj: con play, la primera nota suena.
        output = NullOutput.instances[-1]
        assert output.is_running
        # Todos los bloques se piden en el mismo instante del reloj: con la máquina cargada, el retraso
        # hasta que llega el estado no corre la posición y la primera nota es siempre la del 0.
        started_at = time.monotonic()
        controller.clock.jump(0.0, started_at)
        controller.clock.set_playing(True, started_at)
        buffer = np.zeros((output.block_frames, 2), dtype=np.float32)

        def render_block() -> bool:
            output.render(buffer, started_at)
            return bool(synth.notes_on)

        # El estado del reloj llega por el Pipe: el hilo del host lo adopta enseguida.
        qtbot.waitUntil(render_block, timeout=5000)
        assert synth.notes_on[0] == 60
    finally:
        view.shutdown()
    assert synth.is_closed


@needs_ffmpeg
def test_una_obra_midi_sin_wav_suena_con_el_piano_en_vivo_sobre_silencio(qtbot, tmp_path, synth):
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


def test_si_el_piano_en_vivo_falla_avisa_una_vez_y_sigue_el_wav(qtbot, tmp_path):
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
