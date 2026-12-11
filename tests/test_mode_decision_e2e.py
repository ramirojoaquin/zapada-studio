"""Cuadro de decisión del modo detectado (IMP-04) y el diálogo de importación (IMP-05, IMP-11), con clics reales en la
ventana principal offscreen. La cola no arranca procesos: cada trabajo se da por terminado a mano. "Escuchar 10 s" suena
con mpv a la salida nula."""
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
from test_instrument_modes_e2e import import_with_mode

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.player.audio_preview import PREVIEW_SECONDS, centered_start
from zapada.app.settings import AppSettings
from zapada.app.tasks.import_session import ModeQuestion
from zapada.app.tasks.jobs import JobStatus
from zapada.app.tasks.mode_decision_dialog import PAGE_CHOOSING, PAGE_DETECTED
from zapada.app.work import work_loader
from zapada.works import library, pipeline
from zapada.works.modes import (
    CHOSEN_BY_DETECTION,
    CHOSEN_BY_USER,
    MODE_BAND,
    MODE_DETECT,
    MODE_ORCHESTRA,
    MODE_PIANO_SOLO,
    ModeChoice,
    read_mode,
)
from zapada.works.work import WorkPaths

AUDIO_SECONDS = 30.0
SAMPLE_RATE = 22050


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_AUDIO_DEVICE", "null")
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    monkeypatch.setattr(library, "quick_dir_for", lambda: tmp_path / "quick" / "new-work")
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    monkeypatch.setattr(main.queue, "_schedule", lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    yield main
    for dialog in main.tasks.dialogs.values():
        if dialog.mode_panel is not None:
            dialog.mode_panel.dialog.preview.stop()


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
    return session, window.tasks.dialogs[session]


class FakeClock:
    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(window):
    fake = FakeClock()
    window.queue.clock = fake
    return fake


SAFE_BAND = ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, False, {"clap": {"piano": 0.02, "orchestra": 0.08, "many": 0.9}})


def test_a_safe_detection_counts_down_without_a_dialog_and_continues_at_zero(qtbot, window, detected_import, clock):
    session, progress = detected_import
    panel = progress.mode_panel
    decision = panel.dialog
    assert not panel.isVisible() and not decision.isVisible()
    finish_detection(window, session, SAFE_BAND)
    assert panel.isVisible() and not decision.isVisible()
    assert panel.message.text() == "Detected: Band. It continues by itself in 10 s."
    assert panel.follow_now_button.isVisible() and panel.change_button.isVisible()
    assert not panel.decide_button.isVisible()
    clock.now += 4
    qtbot.waitUntil(lambda: panel.message.text().endswith("in 6 s."), timeout=2000)
    assert "separate-stems" not in stages(session)
    clock.now += 6
    qtbot.waitUntil(lambda: session.mode_question == ModeQuestion.NONE, timeout=2000)
    assert not panel.isVisible() and not decision.isVisible()
    assert "separate-stems" in stages(session)
    assert stored_mode(session).chosen_by == CHOSEN_BY_DETECTION


def test_continue_now_skips_the_rest_of_the_countdown(window, detected_import, clock):
    session, progress = detected_import
    panel = progress.mode_panel
    finish_detection(window, session, ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_DETECTION))
    click(panel.follow_now_button)
    assert session.mode_question == ModeQuestion.NONE and not panel.isVisible()
    # Piano solo and orchestra transcribe the mix and are separated too (every mode separates).
    assert stages(session)[-4:] == ["transcribe-audio", "score", "separate-stems", "curate-stems"]


def test_change_the_mode_during_the_countdown_stops_it_and_asks(qtbot, window, detected_import, clock):
    session, progress = detected_import
    panel = progress.mode_panel
    decision = panel.dialog
    finish_detection(window, session, SAFE_BAND)
    click(panel.change_button)
    assert decision.isVisible() and decision.isModal()
    assert decision.stack.currentIndex() == PAGE_CHOOSING
    assert decision.mode_buttons[MODE_ORCHESTRA].text() == "Orchestra (experimental)"
    assert all(button.isVisible() for button in decision.mode_buttons.values())
    clock.now += 3600
    qtbot.wait(500)
    assert session.mode_question == ModeQuestion.CHOOSING
    assert "separate-stems" not in stages(session), "la cuenta no sigue cuando pidió cambiar"
    click(decision.mode_buttons[MODE_ORCHESTRA])
    assert not decision.isVisible() and not panel.isVisible()
    # Piano solo and orchestra transcribe the mix and are separated too (every mode separates).
    assert stages(session)[-4:] == ["transcribe-audio", "score", "separate-stems", "curate-stems"]
    assert (stored_mode(session).value, stored_mode(session).chosen_by) == (MODE_ORCHESTRA, CHOSEN_BY_USER)


def test_escape_decides_nothing_and_the_dialog_can_be_reopened_from_the_strip(qtbot, window, detected_import, clock):
    session, progress = detected_import
    panel = progress.mode_panel
    decision = panel.dialog
    finish_detection(window, session, SAFE_BAND)
    click(panel.change_button)
    QTest.keyClick(decision, Qt.Key.Key_Escape)
    assert not decision.isVisible()
    assert session.mode_question == ModeQuestion.CHOOSING and session.is_active
    assert panel.isVisible() and panel.decide_button.isVisible() and not panel.follow_now_button.isVisible()
    assert panel.message.text() == "Detected: Band. It is waiting for your decision."
    assert stages(session) == ["detect-mode", "analyze"]
    click(panel.decide_button)
    assert decision.isVisible() and decision.stack.currentIndex() == PAGE_CHOOSING
    click(decision.back_button)
    assert decision.stack.currentIndex() == PAGE_DETECTED
    assert decision.continue_button.text() == "Continue with Band"
    click(decision.continue_button)
    assert "separate-stems" in stages(session)


def test_in_the_background_a_safe_detection_continues_by_itself(qtbot, window, detected_import, clock):
    session, progress = detected_import
    progress.close()
    finish_detection(window, session, SAFE_BAND)
    qtbot.wait(300)
    assert not progress.isVisible(), "una detección segura no trae la ventana al frente"
    assert session.mode_question == ModeQuestion.COUNTDOWN
    clock.now += 11
    qtbot.waitUntil(lambda: "separate-stems" in stages(session), timeout=2000)


def test_a_doubtful_detection_never_counts_down_and_enter_follows_the_provisional_mode(qtbot, window,
                                                                                        detected_import, clock):
    session, progress = detected_import
    panel = progress.mode_panel
    decision = panel.dialog
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    qtbot.waitUntil(decision.isVisible, timeout=2000)
    assert not panel.follow_now_button.isVisible()
    assert decision.continue_button.isDefault()
    clock.now += 3600
    qtbot.wait(500)
    assert session.mode_question == ModeQuestion.DOUBTFUL
    QTest.keyClick(decision, Qt.Key.Key_Return)
    assert not decision.isVisible()
    assert "separate-stems" in stages(session)
    assert stored_mode(session).chosen_by == CHOSEN_BY_USER


def test_a_doubtful_detection_asks_listens_10_seconds_and_runs_the_shared_steps_meanwhile(
        qtbot, window, detected_import):
    session, progress = detected_import
    panel = progress.mode_panel
    decision = panel.dialog
    progress.close()
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True,
                                                 scores={"clap": {"piano": 0.0, "orchestra": 0.45, "many": 0.55}}))
    qtbot.waitUntil(lambda: progress.isVisible() and decision.isVisible(), timeout=2000)
    assert decision.windowTitle() == "I am not sure about the mode"
    assert decision.headline.text() == "It looks like Band, but it could be an orchestra."
    assert "55 % like a band and 45 % like an orchestra" in decision.reason.text()
    assert decision.notice.text() == "Meanwhile, the steps that serve both are already running."
    assert panel.message.text() == ("It is not clear whether it is a band or an orchestra. "
                                    "It is waiting for your decision.")
    analyze = next(job for job in session.jobs if job.stage == "analyze")
    assert analyze.is_active, "el análisis, común a banda y orquesta, ya está en la cola"
    # Band and orchestra both separate: the separation runs meanwhile, the transcription waits for the mode.
    assert "separate-stems" in stages(session) and "transcribe-audio" not in stages(session)
    qtbot.wait(400)
    assert session.mode_question == ModeQuestion.DOUBTFUL

    assert decision.listen_button.text() == "Listen 10 s"
    click(decision.listen_button)
    preview = decision.preview
    assert preview.is_playing
    assert decision.listen_button.text() == "Stop"
    player = preview.player
    assert [output["name"] for output in player["ao"]] == ["null"]
    assert float(player["start"]) == pytest.approx(centered_start(AUDIO_SECONDS))
    assert float(player["length"]) == pytest.approx(PREVIEW_SECONDS)
    qtbot.waitUntil(lambda: (player.time_pos or 0.0) > centered_start(AUDIO_SECONDS) + 0.2, timeout=5000)
    assert preview._end_timer.isActive() and preview._end_timer.interval() == 10_000
    click(decision.listen_button)
    assert not preview.is_playing
    assert decision.listen_button.text() == "Listen 10 s"

    click(decision.listen_button)
    assert preview.is_playing
    click(decision.change_button)
    click(decision.mode_buttons[MODE_BAND])
    assert not preview.is_playing, "elegir el modo frena la escucha"
    assert not panel.isVisible()
    assert stages(session)[-2:] == ["separate-stems", "curate-stems"] and "transcribe-audio" not in stages(session)
    stored = stored_mode(session)
    assert (stored.value, stored.chosen_by, stored.doubtful) == (MODE_BAND, CHOSEN_BY_USER, False)


def test_following_a_doubtful_detection_takes_the_provisional_mode_as_the_users(window, detected_import):
    session, progress = detected_import
    decision = progress.mode_panel.dialog
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    click(decision.continue_button)
    stored = stored_mode(session)
    assert (stored.value, stored.chosen_by, stored.doubtful) == (MODE_BAND, CHOSEN_BY_USER, False)


def test_answering_piano_solo_to_a_doubtful_detection_transcribes_the_recording(window, detected_import):
    session, dialog = detected_import
    finish_detection(window, session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    decision = dialog.mode_panel.dialog
    click(decision.change_button)
    click(decision.mode_buttons[MODE_PIANO_SOLO])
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
