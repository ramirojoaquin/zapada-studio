"""The stages of the import dialog: every header carries the icon of its state, a stage that is done folds and the
running, waiting or failed one stays open, and the keyboard starts on the main button. Driven with real clicks."""
from __future__ import annotations

import pytest
from job_queue_double import held_queue  # noqa: F401
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_task_progress_compact_e2e import PARTS, parent_of, transcribing
from test_task_progress_layout_e2e import event_line, job_queue, runner  # noqa: F401

from zapada.app.tasks.jobs import JobStatus, StepStatus


def finish_everything(job_queue, dialog, job):
    """Every track of the transcription done, then every job of the import."""
    job_queue._consume(job, "".join(event_line(event="done", step=f"{part}:transcribe") for part in PARTS),
                       is_final=False)
    for pending in dialog.session.jobs:
        if pending.status not in (JobStatus.DONE, JobStatus.FAILED):
            job_queue._finish(pending, JobStatus.DONE, exit_code=0)
    QTest.qWait(0)


def fail_transcription(job_queue, dialog, job):
    job_queue._consume(job, event_line(event="failed", step="bass:transcribe", code="engine_failed", detail="boom"),
                       is_final=False)
    job_queue._finish(job, JobStatus.FAILED, exit_code=1)
    QTest.qWait(0)


def glyph_states(dialog):
    return [header.glyph.state for header in dialog.phase_headers]


def is_folded(header):
    return not header.is_expanded


def test_while_the_import_runs_the_finished_stages_fold_and_the_running_one_stays_open(qtbot, monkeypatch, job_queue,
                                                                                         runner, tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    states = dict(zip((header.text() for header in dialog.phase_headers), glyph_states(dialog), strict=True))
    assert states["Prepare"] == StepStatus.DONE and states["Transcribe"] == StepStatus.RUNNING
    folded = [is_folded(header) for header in dialog.phase_headers]
    assert folded[0] and not folded[-1]
    assert all(is_folded(header) == (header.glyph.state == StepStatus.DONE) for header in dialog.phase_headers)


def test_when_everything_is_done_every_stage_is_folded_with_its_done_icon(qtbot, monkeypatch, job_queue, runner,
                                                                           tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    finish_everything(job_queue, dialog, job)
    assert not dialog.session.is_active
    assert dialog.phase_headers and all(is_folded(header) for header in dialog.phase_headers)
    assert glyph_states(dialog) == [StepStatus.DONE] * len(dialog.phase_headers)
    assert all(row.isHidden() for row in dialog.step_rows)


def test_a_click_unfolds_and_folds_a_stage_and_the_choice_survives_the_next_refresh(qtbot, monkeypatch, job_queue,
                                                                                    runner, tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    finish_everything(job_queue, dialog, job)
    header = dialog.phase_headers[1]
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not is_folded(header))
    assert header.glyph.state == StepStatus.DONE
    dialog.refresh()
    assert all(is_folded(other) for other in dialog.phase_headers if other is not header)
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: is_folded(header))


def test_a_stage_the_user_unfolded_while_the_import_runs_stays_open_when_it_finishes(qtbot, monkeypatch, job_queue,
                                                                                      runner, tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    header = dialog.phase_headers[0]
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not is_folded(header))
    finish_everything(job_queue, dialog, job)
    assert not is_folded(header) and all(is_folded(other) for other in dialog.phase_headers[1:])


def test_a_failure_keeps_its_stage_open_with_the_error_icon(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    fail_transcription(job_queue, dialog, job)
    header = dialog.phase_headers[-1]
    assert header.glyph.state == StepStatus.FAILED and not is_folded(header)
    assert not parent_of(dialog).isHidden()
    assert all(is_folded(other) for other in dialog.phase_headers[:-1] if other.glyph.state == StepStatus.DONE)


def test_a_failed_stage_folds_and_unfolds_by_hand_and_keeps_its_error_icon(qtbot, monkeypatch, job_queue, runner,
                                                                          tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    fail_transcription(job_queue, dialog, job)
    header = dialog.phase_headers[-1]
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: is_folded(header))
    assert header.glyph.state == StepStatus.FAILED and parent_of(dialog).isHidden()
    dialog.refresh()
    assert is_folded(header)
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not is_folded(header))
    assert not parent_of(dialog).isHidden()


def test_every_stage_header_shows_its_caret_and_is_a_unit_with_its_steps(qtbot, monkeypatch, job_queue, runner,
                                                                       tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    for header in dialog.phase_headers:
        assert header.is_toggleable and not header.caret.isHidden()
    group = dialog.phase_headers[-1].parentWidget()
    assert group.objectName() == "TaskStage" and parent_of(dialog) in group.findChildren(type(parent_of(dialog)))


def test_a_running_stage_folds_by_hand_and_its_header_keeps_the_progress_line(qtbot, monkeypatch, job_queue, runner,
                                                                             tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    header = dialog.phase_headers[-1]
    assert header.is_expanded and header.summary.text() == "1 of 2 steps"
    job_queue._consume(job, event_line(event="progress", step="bass:transcribe", done=30, total=100, unit="seconds"),
                       is_final=False)
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: is_folded(header))
    assert header.glyph.state == StepStatus.RUNNING and parent_of(dialog).isHidden()
    assert "%" in header.summary.text()
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not is_folded(header))
    assert not parent_of(dialog).isHidden() and header.summary.text() == "1 of 2 steps"


def test_a_stage_the_user_folded_stays_folded_when_its_state_changes(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    header = dialog.phase_headers[-1]
    QTest.mouseClick(header, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: is_folded(header))
    job_queue._consume(job, event_line(event="done", step="bass:transcribe"), is_final=False)
    dialog.refresh()
    assert is_folded(header)
    fail_transcription(job_queue, dialog, job)
    assert is_folded(header) and header.glyph.state == StepStatus.FAILED
    finish_everything(job_queue, dialog, job)
    assert is_folded(header)


def test_space_and_enter_fold_and_unfold_a_running_stage_with_the_keyboard(qtbot, monkeypatch, job_queue, runner,
                                                                          tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    header = dialog.phase_headers[-1]
    header.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(header, Qt.Key.Key_Space)
    assert is_folded(header)
    QTest.keyClick(header, Qt.Key.Key_Return)
    assert not is_folded(header)
    QTest.mouseClick(header.caret, Qt.MouseButton.LeftButton)
    assert is_folded(header)


def test_a_click_on_a_stage_does_not_leave_a_focus_frame(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog, _job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    QTest.mouseClick(dialog.phase_headers[0], Qt.MouseButton.LeftButton)
    assert not any(header.hasFocus() for header in dialog.phase_headers)


@pytest.mark.parametrize("is_done", [True, False])
def test_the_keyboard_starts_on_the_main_button_never_on_a_stage_row(qtbot, monkeypatch, job_queue, runner, tmp_path,
                                                                      is_done):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path)
    if is_done:
        finish_everything(job_queue, dialog, job)
    dialog.hide()
    dialog.show()
    qtbot.waitExposed(dialog)
    expected = dialog.final_button if is_done else dialog.background_button
    qtbot.waitUntil(lambda: dialog.focusWidget() is expected)
    assert not any(header.hasFocus() for header in dialog.phase_headers)
    QTest.keyClick(dialog, Qt.Key.Key_Tab)
    assert dialog.focusWidget() is not expected
