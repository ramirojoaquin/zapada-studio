"""Grabarse tocando con clics reales sobre la ventana entera (COMP-04): el reproductor real (mpv con ao=null y el
mezclador con la salida nula de conftest.py) y un micrófono falso (tests/fake_audio_input.py) que entrega un tono en
tiempo real. Se graban 2 tomas, se renombran, se silencian, se pasan a solo y se les mueve el volumen, se borra una con
su confirmación y el MP4 exportado lleva el tono de la que queda. Ninguna prueba abre un micrófono ni un parlante reales."""
from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from test_curation_palette_e2e import run_from_palette
from test_export_dialog_e2e import open_dialog_from_work_panel, replace_text
from test_mix_ui_e2e import click, drag_slider, right_click
from video_work import make_video_work

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_actions, work_loader
from zapada.app.work import work_view as work_view_module
from zapada.audio.audio_input import AudioInput
from zapada.audio.takes import read_takes
from zapada.works.video_export import build_arguments

INPUT_RATE = 48_000
SECONDS = 5.0
TONE_HZ = 880.0
TAKE_SECONDS = 0.8
CHUNK_SECONDS = 0.1
LATENCY_MS = 40.0
PALETTE_LABEL = "Record myself playing along: on or off"


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def backend() -> FakeInputBackend:
    return FakeInputBackend(sample_rate=INPUT_RATE)


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, backend):
    monkeypatch.setattr(work_actions, "export_arguments",
                        lambda request: build_arguments(replace(request, encoder="libx264", workers=2)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    settings.input_latency_ms = LATENCY_MS
    window = main_window.MainWindow(settings, AudioInput(backend))
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=20000)
    window.work_view.shutdown()
    window.audio_input.close()


def tone(seconds: float, start: float) -> np.ndarray:
    time = start + np.arange(round(seconds * INPUT_RATE)) / INPUT_RATE
    return (0.5 * np.sin(2 * np.pi * TONE_HZ * time)).astype(np.float32)


def play_into_microphone(qtbot, backend, seconds: float = TAKE_SECONDS) -> None:
    """Toca un tono al micrófono falso en tiempo real, en bloques de 0,1 s (el reloj de la obra corre mientras tanto)."""
    played = 0.0
    while played < seconds - 1e-9:
        backend.active_stream.push(tone(CHUNK_SECONDS, played))
        played += CHUNK_SECONDS
        qtbot.wait(round(CHUNK_SECONDS * 1000))


def answer_confirmation(answer: QMessageBox.StandardButton) -> None:
    """Contesta la pregunta modal que se abra, apenas el bucle de eventos la muestre."""
    def respond() -> None:
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox), box
        QTest.mouseClick(box.button(answer), Qt.MouseButton.LeftButton)

    QTimer.singleShot(150, respond)


def record_a_take(qtbot, window, backend) -> None:
    strip = window.work_view.takes_strip
    count = len(strip.rows)
    click(strip.record_button)
    qtbot.waitUntil(lambda: window.work_view.takes.is_recording(), timeout=5000)
    assert backend.running_streams == 1 and strip.record_button.isChecked() and strip.record_label.text()
    play_into_microphone(qtbot, backend)
    click(strip.record_button)
    qtbot.waitUntil(lambda: len(strip.rows) == count + 1, timeout=10000)
    assert backend.running_streams == 0 and not window.work_view.takes.is_recording()


def exported_samples(path: Path, sample_rate: int = 44_100) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sample_rate), "-f",
                          "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def band_level(samples: np.ndarray, start: float, end: float, sample_rate: int = 44_100) -> float:
    """La amplitud del tono grabado (880 Hz) entre `start` y `end`: ninguna pista de la obra suena a esa frecuencia."""
    segment = samples[round(start * sample_rate):round(end * sample_rate)]
    time = np.arange(len(segment)) / sample_rate
    return float(abs(np.sum(segment * np.exp(-2j * np.pi * TONE_HZ * time))) * 2 / max(len(segment), 1))


def test_recording_two_takes_editing_them_and_exporting_the_one_that_stays(qtbot, window, backend, tmp_path):
    root = make_video_work(tmp_path / "obra", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    controller = view.controller
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: controller.clock.duration > SECONDS - 1, timeout=15000)
    view.sidebar.show_page("tracks")
    strip = view.takes_strip
    assert strip.isVisible() and strip.record_button.isEnabled() and not strip.rows
    posted: list[str] = []
    view.message_posted.connect(posted.append)

    # A otra velocidad la toma no quedaría a tiempo: se niega con su explicación y no abre el micrófono.
    controller.set_speed_percent(80)
    click(strip.record_button)
    assert any("100 % speed" in text for text in posted) and backend.running_streams == 0
    assert not view.takes.is_recording()
    controller.set_speed_percent(100)

    # La toma 1, con el botón; la 2, desde la paleta de comandos y cerrada con el botón.
    record_a_take(qtbot, window, backend)
    first = read_takes(view.paths)[0]
    assert first.name == "Take 1" and first.latency_ms == LATENCY_MS and first.sample_rate == 44_100
    assert (view.paths.takes_dir / first.file).is_file()
    controller.seek(2.0)
    run_from_palette(window, "record myself", PALETTE_LABEL)
    qtbot.waitUntil(lambda: view.takes.is_recording(), timeout=5000)
    play_into_microphone(qtbot, backend)
    click(strip.record_button)
    qtbot.waitUntil(lambda: len(strip.rows) == 2, timeout=10000)
    takes = read_takes(view.paths)
    assert [take.name for take in takes] == ["Take 1", "Take 2"]
    assert takes[1].start_seconds > takes[0].start_seconds + 1.0
    assert not controller.is_original_active()

    # Renombrar con el teclado, silenciar, solo y volumen: pasan al reproductor y al disco; el clic derecho los reinicia.
    row = strip.rows[takes[0].id]
    replace_text(row.name_edit, "Estribillo")
    QTest.keyClick(row.name_edit, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: read_takes(view.paths)[0].name == "Estribillo", timeout=5000)
    assert strip.rows[takes[0].id].name_edit.text() == "Estribillo"
    row = strip.rows[takes[0].id]
    click(row.mute_button)
    assert controller.mix_state().tracks[takes[0].term].is_muted
    right_click(row.mute_button)
    assert not row.mute_button.isChecked() and takes[0].term not in controller.mix_state().tracks
    click(row.solo_button)
    assert controller.mix_state().tracks[takes[0].term].is_soloed
    right_click(row.solo_button)
    assert not controller.mix_state().tracks
    drag_slider(row.volume.slider, 40)
    assert abs(controller.mix_state().tracks[takes[0].term].volume_percent - 40) <= 2
    right_click(row.volume.slider)
    assert row.volume.slider.value() == 100 and takes[0].term not in controller.mix_state().tracks
    assert set(controller.known_track_ids()) >= {take.term for take in takes}

    # Borrar pide confirmación: "No" la deja, "Sí" la saca de la lista, de takes.json y del disco.
    doomed = strip.rows[takes[1].id]
    answer_confirmation(QMessageBox.StandardButton.No)
    click(doomed.delete_button)
    assert len(strip.rows) == 2 and len(read_takes(view.paths)) == 2
    answer_confirmation(QMessageBox.StandardButton.Yes)
    click(doomed.delete_button)
    qtbot.waitUntil(lambda: len(strip.rows) == 1, timeout=5000)
    assert [take.id for take in read_takes(view.paths)] == [takes[0].id]
    assert not (view.paths.takes_dir / takes[1].file).exists()

    # El MP4 exportado desde el diálogo lleva la toma que quedó, en el segundo en que se tocó.
    controller.pause()
    dialog = open_dialog_from_work_panel(qtbot, window)
    output = tmp_path / "videos" / "con-toma.mp4"
    replace_text(dialog.output_edit, str(output))
    click(dialog.export_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    job = window.queue.last_job(root, "export-video")
    assert job is not None
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    samples = exported_samples(output)
    start, end = takes[0].start_seconds, takes[0].start_seconds + takes[0].duration_seconds
    inside = band_level(samples, start + 0.1, end - 0.1)
    outside = band_level(samples, end + 0.3, end + 1.0)
    assert inside > 0.05 > outside * 5, (inside, outside)
    assert json.loads((view.paths.takes_file).read_text(encoding="utf-8"))["version"] == 1
