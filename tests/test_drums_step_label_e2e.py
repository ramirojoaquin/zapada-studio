"""The import dialog names the fine separation of the drums after what the drums are, and shows what it found only
when it ends. Driven with the progress events of a percussion run and of a drum kit run."""
from __future__ import annotations

import pytest
from curated_work import write_stem_curation
from job_queue_double import held_queue  # noqa: F401
from PySide6.QtTest import QTest
from test_task_progress_layout_e2e import FETCH_PLAN, event_line, job_queue, open_dialog, plan, runner, work_root  # noqa: F401

from zapada.app.tasks.jobs import JobStatus
from zapada.works.work import WorkPaths

DRUMS = "separate-drums"
PERCUSSION_STEPS = [("download-model", 2), ("check-memory", 1), ("separate-percussion", 5), ("name-percussion", 2),
                    ("write-stems", 1)]
KIT_STEPS = [("download-model", 2), ("check-memory", 1), ("separate-drums", 5), ("write-stems", 1)]


def drums_row(dialog):
    return next(row for row in dialog.step_rows if row.row.key.endswith(f":{DRUMS}") or DRUMS in row.row.key)


def start_drums(job_queue, dialog, steps):
    session = dialog.session
    job_queue._consume(session.fetch_job, plan(*FETCH_PLAN) + "".join(
        event_line(event="start", step=step) + event_line(event="done", step=step) for step in FETCH_PLAN),
        is_final=False)
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    for done in list(session.jobs[1:]):
        job_queue._finish(done, JobStatus.DONE, exit_code=0)
        session.continue_after(done)
    job = next(job for job in session.jobs if job.stage == DRUMS)
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()
    events = event_line(event="plan", steps=[{"id": step, "weight": weight, "group": DRUMS} for step, weight in steps])
    events += event_line(event="start", step=steps[2][0])
    events += event_line(event="progress", step=steps[2][0], done=54, total=377, unit="blocks")
    job_queue._consume(job, events, is_final=False)
    QTest.qWait(0)
    return job


def text_of(row):
    return row.row.label, row.description.text(), row.trail.text(), row.detail.text()


@pytest.mark.parametrize(("steps", "found", "title", "description", "names"), [
    (PERCUSSION_STEPS, ["congas", "claves+cowbell"], "Fine separation: percussion",
     "Each percussion instrument in its own track", "Found: Claves and Cowbell, Congas"),
    (KIT_STEPS, ["kick", "snare", "hi_hat"], "Fine separation: drum kit",
     "Each piece of the kit in its own track", "Found: Kick, Snare, Hi-hat")])
def test_the_row_follows_the_run_and_lists_only_what_was_found(qtbot, monkeypatch, job_queue, runner, tmp_path, steps,
                                                               found, title, description, names):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    job = start_drums(job_queue, dialog, steps)
    label, shown, trail, detail = text_of(drums_row(dialog))
    assert label == title and shown == description
    assert trail == "" and "54 of 377" in detail
    assert not any(piece in detail.lower() for piece in ("kick", "snare", "hi-hat", "cymbal"))
    job_queue._consume(job, event_line(event="subject", step=steps[2][0], kind="found", items=found)
                       + event_line(event="done", step=steps[2][0]), is_final=False)
    QTest.qWait(0)
    label, shown, trail, detail = text_of(drums_row(dialog))
    assert label == title and trail == names
    job_queue._finish(job, JobStatus.DONE, exit_code=0)
    QTest.qWait(0)
    label, shown, trail, detail = text_of(drums_row(dialog))
    assert label == title and detail == names


def test_before_the_plan_arrives_the_row_follows_the_curation(qtbot, monkeypatch, job_queue, runner, tmp_path):
    root = work_root(tmp_path, "Nocturne")
    write_stem_curation(WorkPaths(root), {"drums": -10.0}, drums_kind="percussion")
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, root)
    dialog.session.start_pipeline(dialog.session.root)
    QTest.qWait(0)
    rows = [row for row in dialog.step_rows if DRUMS in row.row.key]
    assert rows and all(row.row.label == "Fine separation: percussion" for row in rows)
