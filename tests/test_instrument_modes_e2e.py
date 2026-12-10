"""Modos de obra en la interfaz: el selector de los dos diálogos de importación, lo que se encola según el modo y la
acción "Separar instrumentos" del panel de la obra. El pipeline va simulado: la cola no arranca procesos y cada
trabajo se da por terminado a mano."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from curated_work import write_stem_curation
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QMessageBox
from work_view_support import wait_for_notes

from zapada.app import main_window
from zapada.app.library.import_session import ModeQuestion
from zapada.app.library.library_view import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.work import work_loader
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.works import library, pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import (
    CHOSEN_BY_DETECTION,
    CHOSEN_BY_USER,
    MODE_BAND,
    MODE_DETECT,
    MODE_ORCHESTRA,
    MODE_PIANO_SOLO,
    ModeChoice,
    mode_value,
)
from zapada.works.work import WorkPaths

SOURCE_URL = "https://example.com/video"


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    monkeypatch.setattr(library, "quick_dir_for", lambda: tmp_path / "quick" / "new-work")
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    monkeypatch.setattr(main.queue, "_schedule", lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    return main


def click_radio(radio) -> None:
    """Clic sobre el indicador del botón de radio: el centro de un botón ancho cae fuera de su zona activa."""
    QTest.mouseClick(radio, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(10, radio.height() // 2))


def drive_dialog(mode: str, source: str = "") -> None:
    """Con el diálogo modal abierto: escribe la fuente si falta, elige el modo con un clic real y acepta con otro.
    Si algo falla cierra el diálogo, para que exec() vuelva y el test no se cuelgue."""
    dialog = QApplication.activeModalWidget()
    try:
        assert isinstance(dialog, NewWorkDialog)
        if source:
            dialog.source_edit.setText(source)
        click_radio(dialog.quick_radio)
        radio = dialog.mode_radios[mode]
        click_radio(radio)
        assert radio.isChecked()
        ok_button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        QTest.mouseClick(ok_button, Qt.MouseButton.LeftButton)
    except BaseException:
        if dialog is not None:
            dialog.reject()
        raise


def import_with_mode(window, monkeypatch, is_url: bool, mode: str):
    """Abre el diálogo de la importación por URL o de un archivo local, elige el modo y devuelve la sesión."""
    if is_url:
        QTimer.singleShot(50, lambda: drive_dialog(mode, SOURCE_URL))
        window.start_new_from_url()
    else:
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: ("/music/song.mp3", ""))
        QTimer.singleShot(50, lambda: drive_dialog(mode))
        window.start_open_local()
    return window.tasks.sessions[-1]


def finish_fetch(window, session) -> None:
    """Simula que el fetch terminó: deja obra.json y da por hecho el trabajo."""
    paths = WorkPaths(session.root)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Obra", "kind": "audio"}), encoding="utf-8")
    session.fetch_job.status = JobStatus.DONE
    window._on_job_finished(session.fetch_job)


def queued_stages(window, session) -> list[str]:
    return [job.stage for job in session.jobs if job.stage != "fetch"]


def follow_the_detected_mode(window, session) -> None:
    """La detección segura cuenta hacia atrás: "Seguir ya" en la franja del diálogo, con un clic real."""
    assert session.mode_question == ModeQuestion.COUNTDOWN
    button = window.tasks.dialogs[session].mode_panel.follow_now_button
    assert button.isVisible()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert session.mode_question == ModeQuestion.NONE


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "archivo-local"])
def test_dialog_defaults_to_detect(qtbot, is_url):
    dialog = NewWorkDialog("", is_url)
    qtbot.addWidget(dialog)
    assert dialog.mode() == MODE_DETECT
    assert dialog.request().mode == MODE_DETECT


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "archivo-local"])
def test_dialog_defaults_to_a_quick_work(qtbot, is_url):
    dialog = NewWorkDialog("", is_url)
    qtbot.addWidget(dialog)
    assert dialog.quick_radio.isChecked() and not dialog.project_radio.isChecked()
    assert dialog.request().is_quick


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "archivo-local"])
def test_right_click_on_the_work_kind_goes_back_to_quick(qtbot, is_url):
    dialog = NewWorkDialog("", is_url)
    qtbot.addWidget(dialog)
    dialog.show()
    click_radio(dialog.project_radio)
    assert dialog.project_radio.isChecked()
    QApplication.sendEvent(dialog.project_radio,
                           QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert dialog.quick_radio.isChecked()
    assert dialog.quick_radio.toolTip().endswith("Right click: reset to " + dialog.quick_radio.text())


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "archivo-local"])
@pytest.mark.parametrize("mode", [MODE_DETECT, MODE_PIANO_SOLO, MODE_BAND, MODE_ORCHESTRA])
def test_each_mode_chosen_with_clicks_reaches_the_import(window, monkeypatch, is_url, mode):
    session = import_with_mode(window, monkeypatch, is_url, mode)
    assert session.request.mode == mode
    kind = session.request.kind
    assert session.pending_stages == pipeline.import_steps(kind, mode)
    finish_fetch(window, session)
    stages = queued_stages(window, session)
    document = pipeline.read_work_document(WorkPaths(session.root))
    if mode == MODE_DETECT:
        assert stages == ["detect-mode", "analyze"]
        assert "mode" not in document
    elif mode == MODE_BAND:
        assert stages == ["separate-stems", "curate-stems", "analyze"]
        assert mode_value(document) == MODE_BAND
    else:
        # Piano solo and orchestra transcribe the mix and are separated too.
        assert stages == [*pipeline.pipeline_steps(kind), "separate-stems", "curate-stems"]
        assert mode_value(document) == mode
    if mode != MODE_DETECT:
        assert document["mode"]["chosen_by"] == CHOSEN_BY_USER


def test_detected_band_queues_the_whole_separation_then_the_notes_of_all_tracks(qtbot, window, monkeypatch):
    session = import_with_mode(window, monkeypatch, True, MODE_DETECT)
    finish_fetch(window, session)
    detect_job = next(job for job in session.jobs if job.stage == "detect-mode")
    pipeline.record_mode(WorkPaths(session.root), ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    detect_job.status = JobStatus.DONE
    window._on_job_finished(detect_job)
    assert "separate-stems" not in queued_stages(window, session)
    follow_the_detected_mode(window, session)
    assert "separate-stems" in queued_stages(window, session)
    assert session.has_follow_up
    separate_job = next(job for job in session.jobs if job.stage == "separate-stems")
    paths = WorkPaths(session.root)
    paths.stems_dir.mkdir(parents=True)
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, [StemEntry(name, f"{name}.flac", "prueba", -20.0)
                                                                     for name in STEMS_FROM_MIX]))
    separate_job.status = JobStatus.DONE
    window._on_job_finished(separate_job)
    # The curation of the 6 tracks decides what the rest of the separation runs: the session waits for it.
    assert session.has_follow_up and "curate-stems" in queued_stages(window, session)
    write_stem_curation(paths, {name: -6.0 for name in STEMS_FROM_MIX}, drums_kind="drum-kit")
    curate_job = next(job for job in session.jobs if job.stage == "curate-stems")
    curate_job.status = JobStatus.DONE
    window._on_job_finished(curate_job)
    assert not session.has_follow_up
    assert queued_stages(window, session)[-6:] == ["separate-vocals", "lyrics", "separate-drums", "separate-others",
                                                   "transcribe-tracks", "score"]
    stages = queued_stages(window, session)
    last_separation = max(stages.index(stage) for stage in pipeline.SEPARATION_STAGES)
    assert all(stages.index(stage) > last_separation for stage in ("transcribe-tracks", "score"))
    assert "transcribe-piano-stem" not in stages


def test_detected_piano_solo_queues_the_usual_transcription_and_the_separation(qtbot, window, monkeypatch):
    session = import_with_mode(window, monkeypatch, True, MODE_DETECT)
    finish_fetch(window, session)
    detect_job = next(job for job in session.jobs if job.stage == "detect-mode")
    pipeline.record_mode(WorkPaths(session.root), ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_DETECTION))
    detect_job.status = JobStatus.DONE
    window._on_job_finished(detect_job)
    follow_the_detected_mode(window, session)
    stages = queued_stages(window, session)
    assert "transcribe-audio" in stages and "score" in stages
    assert stages[-2:] == ["separate-stems", "curate-stems"] and "transcribe-tracks" not in stages
    assert session.has_follow_up


def test_a_failed_detection_queues_nothing_more(window, monkeypatch):
    session = import_with_mode(window, monkeypatch, True, MODE_DETECT)
    finish_fetch(window, session)
    detect_job = next(job for job in session.jobs if job.stage == "detect-mode")
    detect_job.status = JobStatus.FAILED
    before = queued_stages(window, session)
    window._on_job_finished(detect_job)
    assert queued_stages(window, session) == before
    assert not session.has_follow_up


needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="hace falta ffmpeg")


def make_audio_work(root: Path) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    document = {"title": "Obra", "duration": 2.0, "kind": "audio", "proxy": "", "original": "Video/original.audio"}
    (transcription / "obra.json").write_text(json.dumps(document), encoding="utf-8")
    notes = [{"start": index * 0.25, "end": index * 0.25 + 0.2, "pitch": 50 + index, "velocity": 64, "hand": None}
             for index in range(6)]
    (transcription / "midi" / "audio.notes.json").write_text(
        json.dumps({"version": 1, "notes": notes, "pedal": []}), encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    str(transcription / "audio.wav")], check=True)
    return root


@needs_ffmpeg
def test_separate_instruments_button_queues_the_stems_pipeline(qtbot, tmp_path):
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    queue = JobQueue()
    queue._schedule = lambda: None
    view = WorkView(queue, settings)
    qtbot.addWidget(view)
    view.resize(1280, 800)
    requests = []
    view.task_requested.connect(requests.append)
    root = make_audio_work(tmp_path / "audio")
    view.open_work(root)
    wait_for_notes(qtbot, view)
    button = view.actions_panel.separate_button
    assert not button.isHidden()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(requests) == 1
    jobs = requests[0].enqueue()
    assert [job.stage for job in jobs] == list(pipeline.SEPARATION_STEPS)
    document = pipeline.read_work_document(WorkPaths(root))
    assert mode_value(document) == MODE_BAND
    assert document["mode"]["chosen_by"] == CHOSEN_BY_USER
    view.shutdown()


@needs_ffmpeg
def test_separate_instruments_button_is_hidden_when_the_work_already_has_stems(qtbot, tmp_path):
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = WorkView(JobQueue(), settings)
    qtbot.addWidget(view)
    view.resize(1280, 800)
    root = make_audio_work(tmp_path / "audio")
    stems = WorkPaths(root).stems_dir
    stems.mkdir(parents=True)
    (stems / "stems.json").write_text("{}", encoding="utf-8")
    view.open_work(root)
    wait_for_notes(qtbot, view)
    assert view.actions_panel.separate_button.isHidden()
    view.shutdown()


def test_separate_instruments_is_not_offered_for_score_works(qtbot):
    from zapada.app.work.panels import WorkActionsPanel

    panel = WorkActionsPanel()
    qtbot.addWidget(panel)
    assert panel.separate_button.isHidden()
    panel.set_can_separate(True)
    assert not panel.separate_button.isHidden()
    assert MediaKind.SCORE.value == "score"
