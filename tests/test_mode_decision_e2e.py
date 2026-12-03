"""Resultado de la detección de modo en el diálogo de progreso (IMP-04) y el diálogo de importación (IMP-05, IMP-11),
con clics reales en la ventana principal offscreen. La cola no arranca procesos: cada trabajo se da por terminado a
mano, y su reloj es falso para no esperar 10 s reales. "Escuchar 10 s" suena con mpv a la salida nula."""
from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from zapada import library, pipeline
from zapada.app import main_window, work_loader
from zapada.app.audio_preview import PREVIEW_SECONDS, centered_start
from zapada.app.i18n import install_language
from zapada.app.import_session import ModeQuestion
from zapada.app.jobs import JobStatus
from zapada.app.library_view import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.modes import (
    CHOSEN_BY_DETECTION, CHOSEN_BY_USER, MODE_BAND, MODE_DETECT, MODE_ORCHESTRA, MODE_PIANO_SOLO, ModeChoice, read_mode,
)
from zapada.work import WorkPaths
from test_instrument_modes_e2e import import_with_mode

AUDIO_SECONDS = 30.0
SAMPLE_RATE = 22050


class FakeClock:
    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, clock):
    monkeypatch.setenv("ZAPADA_AUDIO_DEVICE", "null")
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    monkeypatch.setattr(library, "quick_dir_for", lambda: tmp_path / "quick" / "new-work")
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    monkeypatch.setattr(main.queue, "_schedule", lambda: None)
    monkeypatch.setattr(main.queue, "clock", clock)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    yield main
    for dialog in main.task_dialogs.values():
        if dialog.mode_panel is not None:
            dialog.mode_panel.preview.stop()


def write_tone(path: Path) -> None:
    """30 s de una senoidal de 440 Hz en WAV de 16 bits: lo que fetch dejaría en audio.wav."""
    frames = b"".join(struct.pack("<h", round(8000 * math.sin(2 * math.pi * 440 * index / SAMPLE_RATE)))
                      for index in range(int(AUDIO_SECONDS * SAMPLE_RATE)))
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(frames)


def finish_fetch(window, session) -> None:
    paths = WorkPaths(session.root)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Obra", "kind": "audio",
                                           "duration": AUDIO_SECONDS}), encoding="utf-8")
    write_tone(paths.audio_file)
    session.fetch_job.status = JobStatus.DONE
    window._on_job_finished(session.fetch_job)


def finish_detection(window, session, choice: ModeChoice) -> None:
    pipeline.record_mode(WorkPaths(session.root), choice)
    job = next(job for job in session.jobs if job.stage == "detect-mode")
    job.status = JobStatus.DONE
    window._on_job_finished(job)


def stages(session) -> list[str]:
    return [job.stage for job in session.jobs if job.stage != "fetch"]


def stored_mode(session):
    return read_mode(pipeline.read_work_document(WorkPaths(session.root)))


def click(button) -> None:
    assert button.isVisible() and button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


@pytest.fixture
def detected_import(window, monkeypatch):
    """Una importación con "Detectarlo automáticamente" elegido con clics, con el fetch terminado."""
    session = import_with_mode(window, monkeypatch, True, MODE_DETECT)
    finish_fetch(window, session)
    return session, window.task_dialogs[session]


def test_a_safe_detection_shows_the_countdown_and_continues_after_10_seconds_without_a_click(
        qtbot, window, detected_import, clock):
    session, dialog = detected_import
    panel = dialog.mode_panel
    assert not panel.isVisible()
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    assert panel.isVisible()
    assert panel.message.text() == "Detected: Band. It continues on its own in 10 s."
    assert panel.change_button.isVisible()
    assert not panel.listen_button.isVisible()
    assert not any(button.isVisible() for button in panel.mode_buttons.values())
    assert "separate-stems" not in stages(session)
    clock.now += 4
    qtbot.waitUntil(lambda: "in 6 s" in panel.message.text(), timeout=2000)
    clock.now += 6
    qtbot.waitUntil(lambda: not panel.isVisible(), timeout=2000)
    assert "separate-stems" in stages(session)
    assert stored_mode(session).chosen_by == CHOSEN_BY_DETECTION


def test_change_mode_stops_the_countdown_and_the_chosen_mode_is_the_users(qtbot, window, detected_import, clock):
    session, dialog = detected_import
    panel = dialog.mode_panel
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    click(panel.change_button)
    assert session.mode_question == ModeQuestion.CHOOSING
    assert panel.message.text() == "Choose what is in the recording."
    assert not panel.change_button.isVisible()
    assert all(button.isVisible() for button in panel.mode_buttons.values())
    assert panel.mode_buttons[MODE_ORCHESTRA].text() == "Orchestra (experimental)"
    clock.now += 30
    qtbot.wait(400)
    assert "separate-stems" not in stages(session)
    click(panel.mode_buttons[MODE_ORCHESTRA])
    assert not panel.isVisible()
    assert stages(session)[-2:] == ["transcribe-audio", "score"]
    assert (stored_mode(session).value, stored_mode(session).chosen_by) == (MODE_ORCHESTRA, CHOSEN_BY_USER)


def test_a_doubtful_detection_asks_listens_10_seconds_and_runs_the_shared_steps_meanwhile(
        qtbot, window, detected_import, clock):
    session, dialog = detected_import
    panel = dialog.mode_panel
    dialog.close()
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    assert dialog.isVisible(), "la pregunta trae el diálogo al frente aunque estuviera cerrado"
    assert panel.message.text() == ("I am not sure what is in the recording: it could be Band or "
                                    "Orchestra (experimental). What is it?")
    assert panel.detail.isVisible()
    assert not panel.change_button.isVisible()
    assert all(button.isVisible() for button in panel.mode_buttons.values())
    analyze = next(job for job in session.jobs if job.stage == "analyze")
    assert analyze.is_active, "el análisis, común a banda y orquesta, ya está en la cola"
    assert "separate-stems" not in stages(session) and "transcribe-audio" not in stages(session)
    clock.now += 600
    qtbot.wait(400)
    assert session.mode_question == ModeQuestion.DOUBTFUL

    assert panel.listen_button.text() == "Listen 10 s"
    click(panel.listen_button)
    preview = panel.preview
    assert preview.is_playing
    assert panel.listen_button.text() == "Stop"
    player = preview.player
    assert [output["name"] for output in player["ao"]] == ["null"]
    assert float(player["start"]) == pytest.approx(centered_start(AUDIO_SECONDS))
    assert float(player["length"]) == pytest.approx(PREVIEW_SECONDS)
    qtbot.waitUntil(lambda: (player.time_pos or 0.0) > centered_start(AUDIO_SECONDS) + 0.2, timeout=5000)
    assert preview._end_timer.isActive() and preview._end_timer.interval() == 10_000
    click(panel.listen_button)
    assert not preview.is_playing
    assert panel.listen_button.text() == "Listen 10 s"

    click(panel.listen_button)
    assert preview.is_playing
    click(panel.mode_buttons[MODE_BAND])
    assert not preview.is_playing, "elegir el modo frena la escucha"
    assert not panel.isVisible()
    assert stages(session)[-1] == "separate-stems"
    stored = stored_mode(session)
    assert (stored.value, stored.chosen_by, stored.doubtful) == (MODE_BAND, CHOSEN_BY_USER, False)


def test_answering_piano_solo_to_a_doubtful_detection_transcribes_the_recording(window, detected_import):
    session, dialog = detected_import
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    click(dialog.mode_panel.mode_buttons[MODE_PIANO_SOLO])
    assert stages(session)[-2:] == ["transcribe-audio", "score"]
    assert stored_mode(session).value == MODE_PIANO_SOLO


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "archivo-local"])
def test_the_import_dialog_says_the_mode_can_be_changed_later_and_marks_orchestra_experimental(qtbot, is_url):
    dialog = NewWorkDialog("", is_url)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.mode_hint.isVisible()
    assert dialog.mode_hint.text().startswith("You can change the mode later")
    assert dialog.mode_radios[MODE_ORCHESTRA].text() == "Orchestra (experimental)"
    assert dialog.mode_radios[MODE_ORCHESTRA].toolTip().startswith("Experimental")


def test_the_import_dialog_hint_is_translated(qtbot):
    assert install_language("es")
    try:
        dialog = NewWorkDialog("", True)
        qtbot.addWidget(dialog)
        assert dialog.mode_hint.text().startswith("El modo se puede cambiar más tarde")
        assert dialog.mode_radios[MODE_ORCHESTRA].text() == "Orquesta (experimental)"
    finally:
        install_language("en")
