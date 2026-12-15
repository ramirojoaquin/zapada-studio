"""The import progress dialog stays short: a step that works track by track folds into one summary line, a stage that
is done folds into one line, and the dialog never grows past its screen. Driven with real clicks and keys."""
from __future__ import annotations

import pytest
from job_queue_double import held_queue  # noqa: F401
from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from test_task_progress_layout_e2e import (  # noqa: F401
    AFTER_SEPARATION,
    TALL_SCREEN,
    event_line,
    is_row_visible,
    job_queue,
    open_dialog,
    plan,
    runner,
    work_root,
)

from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.task_progress import TRACK_LEVEL, TRACKS_LEVEL
from zapada.app.tasks.task_sections import dialog_height_limit
from zapada.works import pipeline

PARTS = ["bass", "guitar", "piano", "strings", "brass", "choir", "harp", "flute"]
LAPTOP_SCREEN = QRect(0, 0, 1366, 728)
SMALL_SCREEN = QRect(0, 0, 1280, 680)


def transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path, screen=TALL_SCREEN, running=("bass", "guitar")):
    """An import in the middle of the transcription: the earlier stages done, 8 tracks under one step, 2 running."""
    monkeypatch.setattr(pipeline, "steps_after_separation", lambda paths, wants_lyrics=True: list(AFTER_SEPARATION))
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"), screen=screen)
    session = dialog.session
    job_queue._consume(session.fetch_job, plan("metadata", "merge") + "".join(
        event_line(event="start", step=step) + event_line(event="done", step=step) for step in ("metadata", "merge")),
        is_final=False)
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    for done in list(session.jobs[1:]):
        job_queue._finish(done, JobStatus.DONE, exit_code=0)
        session.continue_after(done)
    by_stage = {job.stage: job for job in session.jobs}
    for stage in ("separate-vocals", "lyrics", "separate-drums", "separate-others"):
        job_queue._finish(by_stage[stage], JobStatus.DONE, exit_code=0)
    job = by_stage["transcribe-tracks"]
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()
    events = event_line(event="plan", steps=[{"id": f"{part}:transcribe", "weight": 1, "group": f"track:{part}"}
                                             for part in PARTS])
    events += "".join(event_line(event="start", step=f"{part}:transcribe") for part in running)
    job_queue._consume(job, events, is_final=False)
    QTest.qWait(0)
    return dialog, job


def parent_of(dialog):
    return next(row for row in dialog.step_rows if row.level == TRACKS_LEVEL)


def tracks_of(dialog):
    return [row for row in dialog.step_rows if row.level == TRACK_LEVEL]


def test_a_step_with_tracks_starts_folded_into_one_summary_line(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    parent = parent_of(dialog)
    assert all(row.isHidden() for row in tracks_of(dialog))
    assert not parent.summary_box.isHidden()
    assert parent.summary_count.text() == "0 of 8 tracks done"
    assert "bass" in parent.summary_names.text().lower() and "guitar" in parent.summary_names.text().lower()
    assert not parent.is_expanded and parent.caret.accessibleName()


def test_a_click_on_the_row_or_its_caret_or_a_key_opens_and_folds_the_tracks(qtbot, monkeypatch, job_queue, runner,
                                                                              tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    parent = parent_of(dialog)
    QTest.mouseClick(parent, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: all(not row.isHidden() for row in tracks_of(dialog)))
    assert parent.is_expanded and parent.summary_box.isHidden()
    QTest.mouseClick(parent.caret, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: all(row.isHidden() for row in tracks_of(dialog)))
    assert not parent.is_expanded and not parent.summary_box.isHidden()
    parent.setFocus()
    QTest.keyClick(parent, Qt.Key.Key_Space)
    assert all(not row.isHidden() for row in tracks_of(dialog))
    QTest.keyClick(parent, Qt.Key.Key_Return)
    assert all(row.isHidden() for row in tracks_of(dialog))


def test_the_choice_of_the_user_survives_the_progress_of_the_tracks(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    QTest.mouseClick(parent_of(dialog), Qt.MouseButton.LeftButton)
    job_queue._consume(job, event_line(event="done", step="bass:transcribe")
                       + event_line(event="start", step="piano:transcribe"), is_final=False)
    QTest.qWait(0)
    assert all(not row.isHidden() for row in tracks_of(dialog))
    QTest.mouseClick(parent_of(dialog), Qt.MouseButton.LeftButton)
    job_queue._consume(job, event_line(event="done", step="guitar:transcribe"), is_final=False)
    QTest.qWait(0)
    assert all(row.isHidden() for row in tracks_of(dialog))
    assert parent_of(dialog).summary_count.text() == "2 of 8 tracks done"


def test_a_failed_track_opens_its_step_and_stays_visible(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    job_queue._consume(job, event_line(event="fail", step="guitar:transcribe", error={"code": "gpu-out-of-memory"}),
                       is_final=False)
    QTest.qWait(0)
    failed = [row for row in tracks_of(dialog) if row.row.status == StepStatus.FAILED]
    assert failed and parent_of(dialog).is_expanded
    assert all(not row.isHidden() for row in failed)
    QTest.mouseClick(parent_of(dialog), Qt.MouseButton.LeftButton)
    assert all(not row.isHidden() for row in failed) and all(row.isHidden() for row in tracks_of(dialog)
                                                              if row not in failed)


@pytest.mark.parametrize("screen", [LAPTOP_SCREEN, SMALL_SCREEN])
def test_the_dialog_never_grows_past_a_small_screen_and_the_running_step_stays_in_view(
        qtbot, monkeypatch, job_queue, runner, tmp_path, screen):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path, screen=screen)
    QTest.mouseClick(parent_of(dialog), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.scroll.verticalScrollBar().maximum() > 0)
    assert dialog.frameGeometry().height() <= screen.height()
    frame = dialog.frameGeometry().height() - dialog.geometry().height()
    assert dialog.height() <= dialog_height_limit(screen.height(), frame)
    running = next(row for row in tracks_of(dialog) if row.row.status == StepStatus.RUNNING)
    qtbot.waitUntil(lambda: is_row_visible(dialog, running))


def test_the_dialog_fits_the_screen_at_150_percent_scale(qtbot, monkeypatch, job_queue, runner, tmp_path):
    # At 150 % a 1920x1080 screen offers 1280x720 logical pixels.
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path, screen=QRect(0, 0, 1280, 680))
    QTest.mouseClick(parent_of(dialog), Qt.MouseButton.LeftButton)
    QTest.qWait(50)
    assert dialog.height() <= dialog_height_limit(680, 0)


def test_scrolling_by_hand_stops_the_follow_until_the_running_step_is_in_view(qtbot, monkeypatch, job_queue, runner,
                                                                              tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path, screen=SMALL_SCREEN)
    QTest.mouseClick(parent_of(dialog), Qt.MouseButton.LeftButton)
    bar = dialog.scroll.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    running = next(row for row in tracks_of(dialog) if row.row.status == StepStatus.RUNNING)
    qtbot.waitUntil(lambda: is_row_visible(dialog, running))
    bar.triggerAction(bar.SliderAction.SliderToMinimum)
    qtbot.waitUntil(lambda: bar.value() == 0)
    job_queue._consume(job, event_line(event="done", step="bass:transcribe"), is_final=False)
    QTest.qWait(50)
    assert bar.value() == 0


def test_a_stage_that_finishes_folds_into_one_line_and_opens_with_a_click(qtbot, monkeypatch, job_queue, runner,
                                                                           tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    header = dialog.phase_headers[0]
    assert header.text().startswith("Prepare: ") and header.text().endswith(" steps done")
    widgets = dialog._widgets
    prepare_rows = widgets[1:widgets.index(dialog.phase_headers[1])]
    assert prepare_rows and all(row.isHidden() for row in prepare_rows)
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: header.text() == "Prepare")
    assert all(not row.isHidden() for row in prepare_rows)
    QTest.mouseClick(header.caret, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: header.text().startswith("Prepare: "))
    assert all(row.isHidden() for row in prepare_rows)


def test_a_stage_that_is_not_done_cannot_be_folded(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    header = dialog.phase_headers[-1]
    assert header.text() == "Transcribe" and not header.is_toggleable
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    assert not parent_of(dialog).isHidden()


def test_on_a_short_screen_every_finished_stage_starts_folded(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path, screen=SMALL_SCREEN)
    folded = [header.text() for header in dialog.phase_headers if header.text().endswith(" steps done")]
    assert len(folded) >= 2
