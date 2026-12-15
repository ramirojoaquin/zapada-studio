"""Import in the interface: the two import dialogs, the separation every recording runs, what is queued after the
curation of the separation (several tracks or a solo instrument) and the "Separate instruments" action of the work
panel for a work that has no separated tracks. The pipeline is simulated: the queue starts no processes
and each job is finished by hand."""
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
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.works import library, pipeline
from zapada.works.media import MediaKind
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

SOURCE_URL = "https://example.com/video"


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
    """Click on the radio button indicator: the center of a wide button falls outside its active zone."""
    QTest.mouseClick(radio, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(10, radio.height() // 2))


def drive_dialog(source: str = "") -> None:
    """With the modal dialog open: types the source if missing, chooses a quick work and accepts with real clicks.
    If something fails it closes the dialog, so that exec() returns and the test does not hang."""
    dialog = QApplication.activeModalWidget()
    try:
        assert isinstance(dialog, NewWorkDialog)
        if source:
            dialog.source_edit.setText(source)
        click_radio(dialog.quick_radio)
        ok_button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        QTest.mouseClick(ok_button, Qt.MouseButton.LeftButton)
    except BaseException:
        if dialog is not None:
            dialog.reject()
        raise


def import_work(window, monkeypatch, is_url: bool):
    """Opens the import dialog by URL or from a local file, accepts it and returns the session."""
    if is_url:
        QTimer.singleShot(50, lambda: drive_dialog(SOURCE_URL))
        window.start_new_from_url()
    else:
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: ("/music/song.mp3", ""))
        QTimer.singleShot(50, drive_dialog)
        window.start_open_local()
    return window.tasks.sessions[-1]


def finish_fetch(window, session) -> None:
    """Simulates that the fetch finished: leaves work.json and takes the job as done."""
    paths = WorkPaths(session.root)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Work", "kind": "audio"}), encoding="utf-8")
    session.fetch_job.status = JobStatus.DONE
    window._on_job_finished(session.fetch_job)


def queued_stages(window, session) -> list[str]:
    return [job.stage for job in session.jobs if job.stage != "fetch"]


def finish_stage(window, session, stage: str) -> None:
    job = next(job for job in session.jobs if job.stage == stage)
    job.status = JobStatus.DONE
    window._on_job_finished(job)


def separate(window, session, levels: dict[str, float], discarded: tuple[str, ...] = (), has_audio: bool = False,
             **curation) -> None:
    """Finishes the separation of the mix with the 6 tracks at `levels` (relative to the mix) and its curation; with
    `has_audio` the track files exist, so their spectrograms have something to read."""
    paths = WorkPaths(session.root)
    paths.stems_dir.mkdir(parents=True)
    if has_audio:
        for name in STEMS_FROM_MIX:
            paths.stem_file(name).write_bytes(b"fLaC")
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, [
        StemEntry(name, f"{name}.flac", "test", -20.0 + levels[name]) for name in STEMS_FROM_MIX]))
    finish_stage(window, session, "separate-stems")
    # The curation of the 6 tracks decides what the rest of the separation runs: the session waits for it.
    assert session.has_follow_up and "curate-stems" in queued_stages(window, session)
    write_stem_curation(paths, levels, discarded=discarded, **curation)
    finish_stage(window, session, "curate-stems")
    assert not session.has_follow_up


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "local-file"])
def test_dialog_defaults_to_a_quick_work(qtbot, is_url):
    dialog = NewWorkDialog("", is_url)
    qtbot.addWidget(dialog)
    assert dialog.quick_radio.isChecked() and not dialog.project_radio.isChecked()
    assert dialog.request().is_quick


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "local-file"])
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


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "local-file"])
def test_every_recording_imported_with_clicks_is_separated(window, monkeypatch, is_url):
    session = import_work(window, monkeypatch, is_url)
    assert session.pending_stages == pipeline.import_steps(session.request.kind)
    finish_fetch(window, session)
    assert queued_stages(window, session) == ["separate-stems", "curate-stems", "analyze", "beats"]
    assert "mode" not in pipeline.read_work_document(WorkPaths(session.root))


def test_several_tracks_queue_the_whole_separation_then_the_notes_of_all_tracks(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="drum-kit")
    assert queued_stages(window, session)[-6:] == ["separate-vocals", "lyrics", "separate-drums", "separate-others",
                                                   "analyze-tracks", "transcribe-tracks"]
    stages = queued_stages(window, session)
    last_separation = max(stages.index(stage) for stage in pipeline.SEPARATION_STAGES)
    assert stages.index("transcribe-tracks") > last_separation
    # The spectrograms of the separated tracks are queued once the curation gave the tracks, never before.
    assert stages.index("analyze-tracks") > stages.index("curate-stems")
    # The score is made on demand.
    assert "score" not in stages
    assert "transcribe-piano-stem" not in stages and "transcribe-audio" not in stages


def test_a_solo_piano_queues_only_its_notes(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    silent = tuple(name for name in STEMS_FROM_MIX if name != "piano")
    separate(window, session, {name: 0.0 if name == "piano" else -60.0 for name in STEMS_FROM_MIX}, discarded=silent)
    assert queued_stages(window, session) == ["separate-stems", "curate-stems", "analyze", "beats",
                                              "transcribe-tracks"]
    assert session.expected_stages == [] and session.pending_stages == []
    paths = WorkPaths(session.root)
    # The piano of a solo is transcribed from the mix (Transkun over audio.wav), not from its separated track.
    assert pipeline.stage_files(paths, "transcribe-tracks")[0] == [paths.notes_file("audio")]


needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def make_audio_work(root: Path) -> Path:
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    document = {"title": "Work", "duration": 2.0, "kind": "audio", "proxy": "", "original": "Video/original.audio"}
    (transcription / "work.json").write_text(json.dumps(document), encoding="utf-8")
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
    assert "mode" not in pipeline.read_work_document(WorkPaths(root))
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
