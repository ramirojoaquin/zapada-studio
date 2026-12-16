"""The rules behind the compact progress dialog: how tall it may be, when a stage is done and
what a folded step says about its tracks."""
from __future__ import annotations

from types import SimpleNamespace

from zapada.app.tasks.jobs import StepStatus
from zapada.app.tasks.task_sections import (
    dialog_height_limit,
    is_stage_done,
    is_stage_open,
    stage_duration,
    stage_status,
    summarize_tracks,
)


def row(status, label="track", fraction=None, span=None):
    source = None
    if fraction is not None or span is not None:
        start, end = span if span else (None, None)
        source = SimpleNamespace(fraction=fraction, started_at=start, finished_at=end)
    return SimpleNamespace(status=status, label=label, group=source, job=None)


def test_the_height_limit_is_a_share_of_the_screen_minus_the_window_frame():
    assert dialog_height_limit(720, 30) == int(720 * 0.85) - 30
    assert dialog_height_limit(1080, 0) == int(1080 * 0.85)
    assert dialog_height_limit(20, 100) == 0


def test_a_stage_is_done_when_it_has_steps_and_all_are_done_or_skipped():
    assert is_stage_done([row(StepStatus.DONE), row(StepStatus.SKIPPED)])
    assert not is_stage_done([])
    assert not is_stage_done([row(StepStatus.DONE), row(StepStatus.RUNNING)])
    assert not is_stage_done([row(StepStatus.DONE), row(StepStatus.FAILED)])


def test_the_status_of_a_stage_shows_the_most_urgent_of_its_steps():
    assert stage_status([row(StepStatus.DONE), row(StepStatus.SKIPPED)]) == StepStatus.DONE
    assert stage_status([row(StepStatus.DONE), row(StepStatus.RUNNING), row(StepStatus.FAILED)]) == StepStatus.FAILED
    assert stage_status([row(StepStatus.DONE), row(StepStatus.RUNNING)]) == StepStatus.RUNNING
    assert stage_status([row(StepStatus.DONE), row(StepStatus.PENDING)]) == StepStatus.RUNNING
    assert stage_status([row(StepStatus.WAITING), row(StepStatus.PENDING)]) == StepStatus.WAITING
    assert stage_status([row(StepStatus.PENDING)]) == StepStatus.PENDING
    assert stage_status([row(StepStatus.CANCELLED), row(StepStatus.PENDING)]) == StepStatus.CANCELLED


def test_without_a_choice_a_stage_that_is_not_done_is_open_and_a_done_one_folded():
    for status in (StepStatus.RUNNING, StepStatus.WAITING, StepStatus.FAILED, StepStatus.PENDING):
        assert is_stage_open([row(StepStatus.DONE), row(status)], None)
    assert not is_stage_open([row(StepStatus.DONE), row(StepStatus.SKIPPED)], None)


def test_what_the_user_chose_wins_on_a_stage_in_any_state():
    for status in (StepStatus.RUNNING, StepStatus.WAITING, StepStatus.FAILED, StepStatus.PENDING, StepStatus.DONE):
        rows = [row(StepStatus.DONE), row(status)]
        assert not is_stage_open(rows, False)
        assert is_stage_open(rows, True)


def test_the_summary_counts_done_tracks_names_the_running_ones_and_averages_progress():
    summary = summarize_tracks([row(StepStatus.DONE, "Bass"), row(StepStatus.RUNNING, "Piano", fraction=0.5),
                                row(StepStatus.PENDING, "Harp"), row(StepStatus.RUNNING, "Flute", fraction=0.0)])
    assert (summary.done, summary.total) == (1, 4)
    assert summary.running_names == ("Piano", "Flute")
    assert summary.fraction == (1.0 + 0.5) / 4


def test_the_summary_of_no_tracks_is_empty():
    summary = summarize_tracks([])
    assert (summary.done, summary.total, summary.running_names, summary.fraction) == (0, 0, (), 0.0)


def test_a_stage_lasts_from_its_first_start_to_its_last_end():
    rows = [row(StepStatus.DONE, fraction=1.0, span=(10.0, 20.0)),
            row(StepStatus.DONE, fraction=1.0, span=(15.0, 42.0))]
    assert stage_duration(rows) == 32.0
    assert stage_duration([row(StepStatus.DONE)]) is None
