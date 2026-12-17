"""Layout of the progress dialog: one compact line per step, every step visible without scrolling when the screen
allows it (and the running one followed when it does not), a header with the work's title instead of the raw address
and a counter that is never cut, a footer that says how many steps are left, and its buttons clicked for real."""
import json
import time

import pytest
from job_queue_double import held_queue
from PySide6.QtCore import QPoint, QRect, QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.settings import AppSettings
from zapada.app.tasks import step_labels
from zapada.app.tasks.error_messages import error_message
from zapada.app.tasks.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_progress import TRACK_LEVEL, TRACKS_LEVEL, TaskProgressDialog, display_address, work_heading
from zapada.errors import ErrorInfo
from zapada.works import pipeline
from zapada.works.work import WorkPaths

SHARED_ADDRESS = "https://www.youtube.com/watch?v=a1B2c3D4e5F&list=RDa1B2c3D4e5F&start_radio=1&pp=8AUB"
# Two fetch rows plus the 12 of the separation and what follows it: 14 steps.
FETCH_PLAN = ["metadata", "merge"]
TALL_SCREEN = QRect(0, 0, 1600, 1000)
# Too short for the 14 steps, so the list scrolls, but taller than the smallest the dialog can be (its header, a few
# rows and its buttons, 283 px with the font metrics of macOS): a screen shorter than that cannot hold the dialog.
SHORT_SCREEN = QRect(0, 0, 1600, 400)
# The Mega's passes: the heads each one tries and what was found once it was measured (the running last pass, not yet).
MEGA_PASSES = ((["accordion", "acoustic-guitar", "banjo"], ["acoustic-guitar", "organ", "violin", "cello", "harp",
                                                          "mandolin", "sitar", "ukulele"]),
               (["organ", "violin", "harp"], ["acoustic-guitar", "organ", "violin", "cello", "harp", "mandolin",
                                              "sitar", "ukulele"]),
               (["saxophone", "flute", "trumpet"], None))


def event_line(**fields):
    return "@@zapada-progress " + json.dumps(fields) + "\n"


def plan(*steps):
    return event_line(event="plan", steps=[{"id": step, "weight": 1} for step in steps])


@pytest.fixture
def job_queue():
    return held_queue()


@pytest.fixture
def runner(job_queue, tmp_path):
    return PipelineRunner(job_queue, AppSettings(QSettings(str(tmp_path / "settings.ini"),
                                                           QSettings.Format.IniFormat)))


def work_root(tmp_path, title=None):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True, exist_ok=True)
    if title is not None:
        paths.work_file.write_text(json.dumps({"title": title}))
    return paths.root


def open_dialog(qtbot, monkeypatch, job_queue, runner, root, title="Nocturne", screen=TALL_SCREEN):
    monkeypatch.setattr(TaskProgressDialog, "available_area", lambda self: screen)
    job = job_queue.enqueue(f"Import: {title}", ["fetch", SHARED_ADDRESS, str(root)], root, "fetch",
                            work_title=title)
    session = ImportSession(job_queue, runner, NewWorkRequest(SHARED_ADDRESS, "", False), title, root, job)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def run_fetch_until(job_queue, dialog, running_step):
    """The fetch sends its plan and runs its steps up to `running_step`, which stays running at 40%."""
    job = dialog.session.fetch_job
    job.status = JobStatus.RUNNING
    job.started_at = job_queue.clock()
    events = plan(*FETCH_PLAN)
    for step in FETCH_PLAN[:FETCH_PLAN.index(running_step)]:
        events += event_line(event="start", step=step) + event_line(event="done", step=step)
    events += event_line(event="start", step=running_step)
    events += event_line(event="progress", step=running_step, done=40, total=100, unit="seconds")
    job_queue._consume(job, events, is_final=False)
    QTest.qWait(0)


def is_row_visible(dialog, row):
    viewport = dialog.scroll.viewport()
    top_left = row.mapTo(viewport, QPoint(0, 0))
    return row.isVisible() and QRect(top_left, row.size()) == QRect(top_left, row.size()) & viewport.rect()


def test_the_address_is_shown_without_its_playlist_and_tracking_parameters():
    assert display_address(SHARED_ADDRESS) == "youtube.com/watch?v=a1B2c3D4e5F"
    assert display_address("https://youtu.be/a1B2c3D4e5F?si=xyz&t=42") == "youtu.be/a1B2c3D4e5F"
    assert display_address("https://vimeo.com/123456/?utm_source=share#comments") == "vimeo.com/123456"
    assert display_address("https://example.com/media?id=7&fbclid=abc") == "example.com/media?id=7"


def test_the_header_prefers_the_title_then_the_address_then_the_file_name():
    assert work_heading(SHARED_ADDRESS, "Morning Waltz") == ("Morning Waltz", False)
    assert work_heading(SHARED_ADDRESS) == ("youtube.com/watch?v=a1B2c3D4e5F", True)
    assert work_heading("/home/someone/videos/rehearsal take 3.mp4") == ("rehearsal take 3.mp4", False)
    assert work_heading("Nocturne") == ("Nocturne", False)


def test_with_14_steps_on_a_1000_pixel_screen_every_row_shows_without_a_scroll_bar(qtbot, monkeypatch, job_queue,
                                                                                    runner, tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    run_fetch_until(job_queue, dialog, "merge")
    assert len(dialog.step_rows) == 14
    qtbot.waitUntil(lambda: all(is_row_visible(dialog, row) for row in dialog.step_rows))
    assert not dialog.scroll.verticalScrollBar().isVisible()
    assert dialog.scroll.verticalScrollBar().maximum() == 0
    assert all(is_row_visible(dialog, row) for row in dialog.step_rows)
    assert dialog.frameGeometry().height() <= TALL_SCREEN.height()
    compact = [row for row in dialog.step_rows if row.row.status != StepStatus.RUNNING]
    assert max(row.height() for row in compact) <= 3 * dialog.fontMetrics().height()


def test_on_a_short_screen_the_dialog_stays_inside_it_and_follows_the_running_step(qtbot, monkeypatch, job_queue,
                                                                                    runner, tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"), screen=SHORT_SCREEN)
    session = dialog.session
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    beats = session.jobs[-1]
    for job in session.jobs[1:-1]:
        job_queue._finish(job, JobStatus.DONE, exit_code=0)
    beats.status = JobStatus.RUNNING
    beats.started_at = job_queue.clock()
    job_queue._consume(beats, plan("beats") + event_line(event="start", step="beats"), is_final=False)
    QTest.qWait(0)
    running = next(row for row in dialog.step_rows if row.row.status == StepStatus.RUNNING)
    qtbot.waitUntil(lambda: dialog.scroll.verticalScrollBar().maximum() > 0)
    qtbot.waitUntil(lambda: is_row_visible(dialog, running))
    assert dialog.frameGeometry().height() <= SHORT_SCREEN.height()
    assert dialog.scroll.verticalScrollBar().value() > 0
    assert not is_row_visible(dialog, dialog.step_rows[0])


def test_the_header_shows_the_clean_address_until_the_title_is_known(qtbot, monkeypatch, job_queue, runner,
                                                                     tmp_path):
    root = work_root(tmp_path)
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, root, title=SHARED_ADDRESS)
    assert dialog.work_label.text() == "youtube.com/watch?v=a1B2c3D4e5F"
    assert SHARED_ADDRESS not in dialog.work_label.text()
    WorkPaths(root).work_file.write_text(json.dumps({"title": "Morning Waltz"}))
    run_fetch_until(job_queue, dialog, "metadata")
    assert dialog.work_label.text() == "Morning Waltz"


def test_the_counter_is_never_cut_even_in_the_narrowest_dialog(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    run_fetch_until(job_queue, dialog, "merge")
    dialog.resize(dialog.minimumSizeHint().width(), dialog.height())
    QTest.qWait(0)
    counter = dialog.counter_label
    assert counter.text().startswith("1 of 14 steps")
    assert counter.width() >= counter.fontMetrics().horizontalAdvance(counter.text())


def test_the_footer_says_how_many_steps_are_left_and_when_it_is_finished(qtbot, monkeypatch, job_queue, runner,
                                                                         tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    run_fetch_until(job_queue, dialog, "merge")
    assert "13 steps left" in dialog.status_label.text()
    session = dialog.session
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    for job in session.jobs[1:]:
        job_queue._finish(job, JobStatus.DONE, exit_code=0)
    QTest.qWait(0)
    assert dialog.status_label.text().startswith("Finished")
    assert dialog.final_button.property("variant") == "primary" and dialog.final_button.isDefault()
    opened = []
    session.on_finish = lambda: opened.append(session.root)
    QTest.mouseClick(dialog.final_button, Qt.MouseButton.LeftButton)
    assert opened == [session.root]
    assert not dialog.isVisible()


def test_run_in_background_is_clicked_and_the_jobs_go_on(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    run_fetch_until(job_queue, dialog, "metadata")
    QTest.mouseClick(dialog.background_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible()
    assert dialog.session.fetch_job.status == JobStatus.RUNNING


def test_a_failed_row_expands_with_its_error_and_both_retry_buttons_requeue(qtbot, monkeypatch, job_queue, runner,
                                                                            tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    session = dialog.session
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    separation = session.jobs[1]
    QTest.qWait(0)
    compact_height = dialog.step_rows[1].height()
    separation.error = ErrorInfo("gpu-out-of-memory", detail="CUDA out of memory")
    job_queue._finish(separation, JobStatus.FAILED, exit_code=1)
    QTest.qWait(0)
    failed = next(row for row in dialog.step_rows if row.row.status == StepStatus.FAILED)
    qtbot.waitUntil(lambda: failed.height() > compact_height)
    assert failed.meta.text() == "Failed" and failed.property("state") == "failed"
    assert not failed.retry_button.isHidden()
    assert failed.error.text() == error_message(separation.error) and "CUDA" not in failed.error.text()
    assert failed.error.toolTip() == "CUDA out of memory"
    qtbot.waitUntil(lambda: is_row_visible(dialog, failed))
    QTest.mouseClick(failed.retry_button, Qt.MouseButton.LeftButton)
    assert session.jobs[1] is not separation and session.jobs[1].status == JobStatus.QUEUED
    assert session.failed_row() is None
    again = session.jobs[1]
    job_queue._finish(again, JobStatus.FAILED, exit_code=1)
    QTest.qWait(0)
    assert dialog.retry_button.isVisible()
    QTest.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
    assert session.jobs[1] is not again and session.failed_row() is None


def test_a_failed_step_with_nothing_running_shows_no_time_left(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    session = dialog.session
    monkeypatch.setattr(session.throughput, "remaining", lambda now: 30.0)
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    separation = session.jobs[1]
    separation.status = JobStatus.RUNNING
    dialog.refresh()
    assert session.remaining(time.monotonic()) == 30.0 and not dialog.remaining_label.isHidden()
    separation.error = ErrorInfo("gpu-out-of-memory")
    job_queue._finish(separation, JobStatus.FAILED, exit_code=1)
    QTest.qWait(0)
    assert session.is_active
    assert session.remaining(time.monotonic()) is None and dialog.remaining_label.isHidden()


AFTER_SEPARATION = ["separate-vocals", "lyrics", "separate-drums", "separate-others", "transcribe-tracks",
                    "analyze-tracks"]
PARTS = ["bass", "guitar", "piano", "strings"]
# Longer than any real description, so the fit is measured against the worst case.
LONG_DESCRIPTION = "Finds what each instrument plays so you can follow it note by note"


@pytest.fixture
def long_descriptions(monkeypatch):
    monkeypatch.setattr(step_labels, "STAGE_DESCRIPTIONS",
                        dict.fromkeys(step_labels.STAGE_DESCRIPTIONS, LONG_DESCRIPTION))


def import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path, mega_passes=MEGA_PASSES):
    """An import whose 15 rows span the 4 phases: the fetch (2 rows), the separation and its curation, the analysis
    and the beat, what follows the separation and the transcription with its 4 parts under it; the others are
    separating, with `mega_passes` already sent."""
    monkeypatch.setattr(pipeline, "steps_after_separation",
                        lambda paths, wants_lyrics=True, wants_singing=False: list(AFTER_SEPARATION))
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    session = dialog.session
    job = session.fetch_job
    job_queue._consume(job, plan(*FETCH_PLAN) + "".join(event_line(event="start", step=step)
                                                         + event_line(event="done", step=step)
                                                         for step in FETCH_PLAN), is_final=False)
    job_queue._finish(job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    for done in list(session.jobs[1:]):
        job_queue._finish(done, JobStatus.DONE, exit_code=0)
        session.continue_after(done)
    by_stage = {job.stage: job for job in session.jobs}
    for stage in ("separate-vocals", "lyrics", "separate-drums"):
        job_queue._finish(by_stage[stage], JobStatus.DONE, exit_code=0)
    parts = event_line(event="plan", steps=[{"id": f"{part}:transcribe", "weight": 1, "group": f"track:{part}"}
                                            for part in PARTS])
    job_queue._consume(by_stage["transcribe-tracks"], parts, is_final=False)
    others = by_stage["separate-others"]
    others.status = JobStatus.RUNNING
    others.started_at = job_queue.clock()
    events = plan("separate-others") + event_line(event="start", step="separate-others")
    for number, (heads, found) in enumerate(mega_passes, start=1):
        events += event_line(event="subject", step="separate-others", kind="heads", items=heads, **{"pass": number},
                             passes=len(mega_passes))
        if found is not None:
            events += event_line(event="subject", step="separate-others", kind="found", items=found,
                                 **{"pass": number}, passes=len(mega_passes))
    events += event_line(event="progress", step="separate-others", done=20, total=72, unit="blocks")
    job_queue._consume(others, events, is_final=False)
    QTest.qWait(0)
    return dialog


def test_15_steps_under_4_phase_headers_with_descriptions_fit_a_1000_pixel_screen(qtbot, monkeypatch, job_queue,
                                                                                  runner, tmp_path, long_descriptions):
    dialog = import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path)
    assert len(dialog.step_rows) == 16
    # The fetch finished while the dialog was open: its stage is folded into one line.
    assert [header.text() for header in dialog.phase_headers] == ["Prepare", "Separate", "Listen",
                                                                  "Transcribe"]
    steps = [row for row in dialog.step_rows if row.level != TRACK_LEVEL and not row.isHidden()]
    assert all(row.description.text() == LONG_DESCRIPTION and not row.description.isHidden() for row in steps)
    shown = [row for row in dialog.step_rows if not row.isHidden() and row.level != TRACK_LEVEL]
    qtbot.waitUntil(lambda: all(is_row_visible(dialog, row) for row in shown))
    assert dialog.scroll.verticalScrollBar().maximum() == 0
    assert all(is_row_visible(dialog, header) for header in dialog.phase_headers)
    assert dialog.frameGeometry().height() <= TALL_SCREEN.height()
    order = [row.row.label for row in dialog.step_rows]
    assert order.index("Fine separation: the rest") < order.index("Spectrogram of the full mix")
    assert order.index("Find the beat") < order.index("Transcribe the lyrics")


def test_a_step_that_works_track_by_track_lists_its_tracks_under_one_row(qtbot, monkeypatch, job_queue, runner,
                                                                          tmp_path):
    dialog = import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path)
    levels = [row.level for row in dialog.step_rows]
    parent = dialog.step_rows[levels.index(TRACKS_LEVEL)]
    tracks = [row for row in dialog.step_rows if row.level == TRACK_LEVEL]
    assert levels.count(TRACKS_LEVEL) == 1 and len(tracks) == len(PARTS)
    assert parent.row.label == step_labels.stage_label("transcribe-tracks")
    assert parent.description.text() == step_labels.stage_description("transcribe-tracks")
    position = dialog.step_rows.index(parent)
    assert dialog.step_rows[position + 1:position + 1 + len(PARTS)] == tracks
    assert all(row.description.isHidden() and row.meta.text() == "Pending" for row in tracks)
    assert all(row.layout().contentsMargins().left() > parent.layout().contentsMargins().left() for row in tracks)
    # The transcription counts as one step, however many tracks it works on.
    assert " of 12 steps" in dialog.counter_label.text()


def test_the_running_mega_says_its_pass_and_only_what_it_found(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog = import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path)
    running = next(row for row in dialog.step_rows if row.row.status == StepStatus.RUNNING)
    trail = running.trail.text()
    assert trail == ("Found: Acoustic guitar, Organ, Violin, Cello, Harp, Mandolin, Sitar, Ukulele  \u00b7  "
                     "Nothing new in pass 2")
    assert running.detail.text().startswith("Pass 3 of 3  \u00b7  ")
    assert "Block 20 of 72" in running.detail.text()
    # The heads a pass tries are never listed: the running pass's sax, flute and trumpet are not in the song.
    assert not any(name in trail + running.detail.text() for name in ("Accordion", "Banjo", "Saxophone", "Flute"))
    assert not running.trail.isHidden()
    running.trail.resize(120, running.trail.height())
    qtbot.waitUntil(lambda: running.trail.heightForWidth(120) > 2 * running.trail.fontMetrics().height())
    assert running.trail.wordWrap() and running.trail.text() == trail


def test_the_mega_row_adds_what_each_pass_found_and_ends_with_what_the_curation_kept(qtbot, monkeypatch, job_queue,
                                                                                    runner, tmp_path):
    dialog = import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path, mega_passes=())
    others = next(job for job in dialog.session.jobs if job.stage == "separate-others")

    def send(**fields):
        job_queue._consume(others, event_line(step="separate-others", **fields), is_final=False)
        QTest.qWait(0)
        row = next(row for row in dialog.step_rows if row.row.group is not None
                   and row.row.group.id == "separate-others")
        return row.trail.text() if row.row.status == StepStatus.RUNNING else row.detail.text(), row

    def send_pass(number, heads):
        return send(event="subject", kind="heads", items=heads, **{"pass": number}, passes=3)

    def send_found(items, number=None):
        passes = {} if number is None else {"pass": number, "passes": 3}
        return send(event="subject", kind="found", items=items, **passes)

    trail, row = send_pass(1, ["accordion", "organ"])
    assert trail == "" and row.trail.isHidden()
    assert row.detail.text().startswith("Pass 1 of 3")
    send_pass(2, ["violin", "banjo"])
    assert send_found([], 1)[0] == "Nothing new in pass 1"
    send_pass(3, ["saxophone", "harp"])
    assert send_found(["organ", "violin"], 2)[0] == "Found: Organ, Violin"
    assert send_found(["organ", "violin"], 3)[0] == "Found: Organ, Violin  \u00b7  Nothing new in pass 3"
    # The curation dropped the violin (a leak of the organ): the last list is what it kept.
    assert send_found(["organ"])[0] == "Found: Organ"
    job_queue._consume(others, event_line(event="done", step="separate-others"), is_final=False)
    job_queue._finish(others, JobStatus.DONE, exit_code=0)
    QTest.qWait(0)
    done_row = next(row for row in dialog.step_rows if row.row.group is not None
                    and row.row.group.id == "separate-others")
    assert done_row.row.status == StepStatus.DONE
    assert done_row.detail.text() == "Found: Organ"
    assert send_found([])[0] == "No other instruments found"


def test_long_detail_lines_wrap_inside_their_row_and_nothing_is_elided(qtbot, monkeypatch, job_queue, runner,
                                                                       tmp_path):
    dialog = import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path)
    dialog.resize(380, dialog.height())
    running = next(row for row in dialog.step_rows if row.row.status == StepStatus.RUNNING)
    line_height = running.trail.fontMetrics().height()
    qtbot.waitUntil(lambda: running.trail.height() > 1.5 * line_height)
    assert running.trail.height() >= running.trail.heightForWidth(running.trail.width())
    assert running.trail.text() in running.trail.text() and not hasattr(running.trail, "elided_text")
    assert dialog.frameGeometry().height() <= TALL_SCREEN.height()


def test_a_single_phase_shows_no_headers(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    run_fetch_until(job_queue, dialog, "merge")
    fetch_rows = dialog.session.rows()[:2]
    monkeypatch.setattr(dialog.session, "rows", lambda: fetch_rows)
    dialog.refresh()
    assert len(dialog.step_rows) == 2
    assert dialog.phase_headers == []


def test_each_row_says_what_its_step_gives_the_user(qtbot, monkeypatch, job_queue, runner, tmp_path):
    dialog = import_with_every_phase(qtbot, monkeypatch, job_queue, runner, tmp_path)
    by_label = {row.row.label: row for row in dialog.step_rows}
    assert by_label["Spectrogram of the full mix"].description.text() == "The frequencies of the whole song"
    assert by_label["Fine separation: drums"].description.text() == (
        "Each piece of the kit, or each percussion instrument, in its own track")


def test_steps_not_queued_yet_sit_under_their_phase_with_their_description(qtbot, monkeypatch, job_queue, runner,
                                                                         tmp_path):
    dialog = open_dialog(qtbot, monkeypatch, job_queue, runner, work_root(tmp_path, "Nocturne"))
    session = dialog.session
    job_queue._finish(session.fetch_job, JobStatus.DONE, exit_code=0)
    session.start_pipeline(session.root)
    QTest.qWait(0)
    unqueued = [row for row in dialog.step_rows if row.row.job is None]
    assert unqueued and any(row.row.key.startswith("expected:") for row in unqueued)
    assert all(row.description.text() for row in unqueued)
    order = [row.row.label for row in dialog.step_rows]
    assert order.index("Fine separation: vocals") < order.index("Spectrogram of the full mix")
