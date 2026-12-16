"""Import in the interface: the two import dialogs, the separation every recording runs, what is queued after the
curation of the separation (several tracks or a solo instrument) and the "Separate instruments" action of the work
panel for a work that has no separated tracks. The pipeline is simulated: the queue starts no processes
and each job is finished by hand."""
from __future__ import annotations

import json

import pytest
from curated_work import write_stem_curation
from PySide6.QtCore import QPoint, QRect, QSettings, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QLabel, QMessageBox

from zapada.app import main_window
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.works import library, pipeline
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


def test_several_tracks_queue_the_notes_with_the_separations_after_the_curation(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="drum-kit")
    assert queued_stages(window, session)[-8:] == ["separate-vocals", "lyrics", "separate-drums", "separate-others",
                                                   "analyze-tracks", "transcribe-tracks", "chords", "structure"]
    stages = queued_stages(window, session)
    # The notes are queued after the curation; the queue starts them once the separation of the work is done.
    assert stages.index("transcribe-tracks") > stages.index("curate-stems")
    assert stages.index("separate-others") < stages.index("transcribe-tracks")
    # The spectrograms of the separated tracks are queued once the curation gave the tracks, never before.
    assert stages.index("analyze-tracks") > stages.index("curate-stems")
    # The score is made on demand.
    assert "score" not in stages
    assert "transcribe-piano-stem" not in stages


def test_a_solo_piano_queues_only_its_notes(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    silent = tuple(name for name in STEMS_FROM_MIX if name != "piano")
    separate(window, session, {name: 0.0 if name == "piano" else -60.0 for name in STEMS_FROM_MIX}, discarded=silent)
    assert queued_stages(window, session) == ["separate-stems", "curate-stems", "analyze", "beats",
                                              "transcribe-tracks", "chords", "structure"]
    assert session.expected_stages == [] and session.pending_stages == []
    paths = WorkPaths(session.root)
    # The piano of a solo is transcribed from the mix (Transkun over audio.wav), not from its separated track.
    assert pipeline.stage_files(paths, "transcribe-tracks")[0] == [paths.notes_file("piano-stem")]


def test_the_chords_and_the_sections_are_listed_pending_under_listen_from_the_start(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    listen = next(header for header in dialog.phase_headers if header.text().startswith("Listen"))
    if not any(entry.widget.isVisible() for entry in dialog._entries if entry.phase == "listen"):
        QTest.mouseClick(listen, Qt.MouseButton.LeftButton)
    rows = {entry.widget.row.key: (entry.phase, entry.widget.row.status, entry.widget.isVisible())
            for entry in dialog._entries}
    assert rows["expected:chords"] == ("listen", StepStatus.PENDING, True)
    assert rows["expected:structure"] == ("listen", StepStatus.PENDING, True)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="drum-kit")
    dialog.refresh()
    queued = {entry.widget.row.job.stage: entry.phase for entry in dialog._entries if entry.widget.row.job}
    assert queued["chords"] == queued["structure"] == "listen"
    assert not any(entry.widget.row.key.startswith("expected:") for entry in dialog._entries)


def finish_every_job(window, session) -> None:
    """Ends every job, and the follow-ups each one brings, until the session has nothing left to run."""
    while active := [job for job in session.jobs if job.is_active]:
        active[0].status = JobStatus.DONE
        window._on_job_finished(active[0])


def held_row(session):
    return next((row for row in session.rows() if row.key == "held:separate-drums"), None)


def answer_button(dialog, text):
    return next(button for widget in dialog.step_rows for button in widget.answer_buttons if button.text() == text)


@pytest.mark.parametrize("drums_kind", ["doubtful", "programmed"])
def test_the_drum_split_never_vanishes_after_the_curation(qtbot, window, monkeypatch, drums_kind):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    assert "separate-drums" in session.expected_stages
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind=drums_kind)
    if drums_kind == "programmed":
        assert "separate-drums" in queued_stages(window, session) and held_row(session) is None
        return
    assert "separate-drums" not in queued_stages(window, session)
    row = held_row(session)
    assert row.status == StepStatus.WAITING
    assert row.note == "Waiting for your answer: drum kit or percussion?"
    assert [choice for choice, _text in row.answers] == ["Drum kit", "Percussion"]


def test_answering_a_drum_kit_in_the_dialog_queues_the_drum_split(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="doubtful")
    finish_every_job(window, session)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    assert not session.is_active
    assert "Answer the question" in dialog.status_label.text()
    QTest.mouseClick(answer_button(dialog, "Drum kit"), Qt.MouseButton.LeftButton)
    assert "separate-drums" in queued_stages(window, session)
    assert held_row(session) is None
    decisions = json.loads(WorkPaths(session.root).curation_file.read_text(encoding="utf-8"))["user_decisions"]
    assert [(entry["key"], entry["action"], entry["choice"]) for entry in decisions] == [
        ("mix/drums", "answer", "Drum kit")]


def test_answering_percussion_in_the_dialog_leaves_the_drum_split_skipped_with_its_reason(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="doubtful")
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    QTest.mouseClick(answer_button(dialog, "Percussion"), Qt.MouseButton.LeftButton)
    assert "separate-drums" not in queued_stages(window, session)
    row = held_row(session)
    assert (row.status, row.note, row.answers) == (
        StepStatus.SKIPPED, "Skipped: the drums are orchestral percussion; each sound gets its own lane", ())
    assert not any(widget.answer_buttons for widget in dialog.step_rows)


def test_latin_percussion_shows_the_drum_split_skipped_with_its_style(qtbot, window, monkeypatch):
    """The curation hears Latin percussion: DrumSep does not run and the row of the import dialog says why, with the
    style; clicking the row's step opens nothing to answer."""
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="latin")
    assert "separate-drums" not in queued_stages(window, session)
    row = held_row(session)
    assert (row.status, row.note, row.answers) == (
        StepStatus.SKIPPED, "Skipped: the drums are Latin percussion; each sound gets its own lane", ())
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    widget = next(widget for widget in dialog.step_rows if widget.row.key == "held:separate-drums")
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    assert widget.isVisible() and not widget.answer_buttons
    assert "Latin percussion" in " ".join(label.text() for label in widget.findChildren(QLabel))


def test_discarded_drums_show_the_drum_split_as_skipped(qtbot, window, monkeypatch):
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, discarded=("drums",), has_audio=True)
    row = held_row(session)
    assert (row.status, row.note) == (StepStatus.SKIPPED, "Skipped: the drums track is in Discarded")


def test_a_stage_with_a_waiting_drum_question_never_folds_away(qtbot, window, monkeypatch):
    monkeypatch.setattr(TaskProgressDialog, "available_area", lambda self: QRect(0, 0, 1600, 280))
    session = import_work(window, monkeypatch, True)
    finish_fetch(window, session)
    separate(window, session, {name: -6.0 for name in STEMS_FROM_MIX}, has_audio=True, drums_kind="doubtful")
    finish_every_job(window, session)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    waiting = next(widget for widget in dialog.step_rows if widget.row.status == StepStatus.WAITING)
    assert waiting.isVisible()
    assert all(button.isVisible() for button in waiting.answer_buttons)
