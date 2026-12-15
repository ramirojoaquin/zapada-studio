"""Work panel, Steps section and Reprocess notice, with real clicks: every step with its state and a Do or Redo button,
and the notice that offers to reprocess the steps made by an older version."""
from __future__ import annotations

import json
import shutil
from datetime import datetime

import pytest
from curated_work import write_stem_curation
from job_queue_double import end_job, idle_queue, job_process
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QScrollArea, QWidget
from test_work_actions_e2e import NOTES, make_piano_work

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.tasks.step_labels import STAGE_DESCRIPTIONS, STEP_IMPROVEMENTS
from zapada.app.ui import theme
from zapada.app.ui.toasts import ToastHost
from zapada.app.work.reprocess_dialog import ReprocessDialog
from zapada.progress import PREFIX
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.transcription.notes_io import write_notes_file
from zapada.works import pipeline, step_versions
from zapada.works.step_versions import STEP_VERSIONS
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english")

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def record(root, stage: str, version: int | None = None) -> None:
    """The record a step leaves when it finishes, with the current version unless another one is given."""
    paths = WorkPaths(root)
    paths.steps_dir.mkdir(parents=True, exist_ok=True)
    current = STEP_VERSIONS[stage]
    paths.step_record_file(stage).write_text(json.dumps({
        "version": current.version if version is None else version, "engine": current.engine,
        "finished_at": datetime.now().isoformat()}), encoding="utf-8")


@pytest.fixture
def opened(qtbot, tmp_path):
    """The work view, its notices and task requests collected, and a queue that starts no processes."""
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    queue = JobQueue()
    queue._schedule = lambda: None
    view = WorkView(queue, settings)
    qtbot.addWidget(view)
    view.resize(1280, 800)
    view.show()
    requests, notices = [], []
    view.task_requested.connect(requests.append)
    view.notice_posted.connect(lambda text, kind, actions: notices.append((text, kind, actions)))
    root = make_piano_work(tmp_path / "work")
    yield view, queue, requests, notices, root
    view.shutdown()


def open_and_show(view, qtbot, root) -> None:
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    view.sidebar.show_page("work")


@needs_ffmpeg
def test_every_step_is_listed_with_its_state_and_a_button(opened, qtbot):
    view, _queue, _requests, _notices, root = opened
    record(root, "transcribe-tracks")
    record(root, "separate-stems")
    open_and_show(view, qtbot, root)
    rows = view.actions_panel.steps_section.rows
    assert "transcribe-tracks" in rows and "analyze" in rows
    assert rows["transcribe-tracks"].status_label.text().startswith("Done ")
    assert "with BS-Roformer-SW" in rows["separate-stems"].status_label.text()
    assert rows["transcribe-tracks"].button.text() == "Redo"
    assert rows["analyze"].status_label.text() == "Missing"
    assert rows["analyze"].button.text() == "Do"


@needs_ffmpeg
def test_the_steps_fit_the_sidebar_without_a_horizontal_scroll(opened, qtbot):
    view, _queue, _requests, _notices, root = opened
    open_and_show(view, qtbot, root)
    panel = view.actions_panel
    assert panel.minimumSizeHint().width() <= theme.SIDEBAR_WIDTH
    scroll = next(area for area in view.sidebar.findChildren(QScrollArea) if area.isAncestorOf(panel))
    assert not scroll.horizontalScrollBar().isVisible()
    assert panel.width() <= theme.SIDEBAR_WIDTH


@needs_ffmpeg
def test_redo_queues_the_step_again_through_the_job_queue(opened, qtbot):
    view, queue, requests, _notices, root = opened
    record(root, "transcribe-tracks")
    open_and_show(view, qtbot, root)
    button = view.actions_panel.steps_section.rows["transcribe-tracks"].button
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(requests) == 1 and requests[0].stages == ("transcribe-tracks",)
    assert requests[0].heading().startswith("Redo")
    jobs = requests[0].enqueue()
    assert [job.stage for job in jobs] == ["transcribe-tracks"]
    assert jobs[0].arguments[0] == "transcribe-tracks"
    qtbot.waitUntil(lambda: not button.isEnabled(), timeout=2000)
    assert view.actions_panel.steps_section.rows["transcribe-tracks"].status_label.text().startswith("In the queue")
    queue.cancel_all()
    qtbot.waitUntil(button.isEnabled, timeout=2000)


@needs_ffmpeg
def test_do_queues_a_missing_step(opened, qtbot):
    view, _queue, requests, _notices, root = opened
    open_and_show(view, qtbot, root)
    QTest.mouseClick(view.actions_panel.steps_section.rows["analyze"].button, Qt.MouseButton.LeftButton)
    assert requests[0].stages == ("analyze",)
    assert [job.stage for job in requests[0].enqueue()] == ["analyze"]


@needs_ffmpeg
def test_a_work_with_current_records_says_only_that_steps_are_missing(opened, qtbot):
    """Nothing was made by an older version, so the notice counts only the steps whose outputs are missing."""
    view, _queue, _requests, notices, root = opened
    for stage in STEP_VERSIONS:
        record(root, stage)
    open_and_show(view, qtbot, root)
    required = step_versions.plan_reprocess_sections(WorkPaths(root), view.work_kind, set()).required
    assert required and len(notices) == 1
    assert notices[0][:2] == (f"{len(required)} steps out of date or missing", "info")


def click_center(widget) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())


def click_check(check) -> None:
    """A click on the box of a check, at its left edge."""
    QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(8, check.height() // 2))


@needs_ffmpeg
def test_the_reprocess_notice_queues_the_steps_the_user_keeps(opened, qtbot, monkeypatch):
    view, _queue, requests, notices, root = opened
    record(root, "transcribe-tracks", version=0)
    open_and_show(view, qtbot, root)
    outdated = [report.stage for report in step_versions.report_steps(WorkPaths(root), view.work_kind)
                if report.is_outdated_by_version]
    assert len(outdated) > 1 and "transcribe-tracks" in outdated
    required = step_versions.plan_reprocess_sections(WorkPaths(root), view.work_kind, set()).required
    assert set(outdated) < set(required)
    text, kind, actions = notices[-1]
    assert kind == "info" and text == f"{len(required)} steps made by an older version or missing"

    window = QWidget()
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.show()
    host = ToastHost(window)
    toast = host.show_message(text, kind, actions=actions)
    assert [button.text() for button in toast.action_buttons] == ["Reprocess"]

    closure = step_versions.plan_reprocess(WorkPaths(root), view.work_kind, set())
    assert set(outdated) <= set(closure) and len(closure) > len(outdated)
    seen = {}

    def answer(dialog: ReprocessDialog) -> int:
        dialog.show()
        seen["stages"] = list(dialog.checks)
        seen["all_checked"] = all(check.isChecked() for check in dialog.checks.values())
        seen["lines"] = [label.text() for label in dialog.findChildren(QLabel)]
        qtbot.waitUntil(dialog.accept_button.isEnabled, timeout=5000)
        click_check(dialog.checks[closure[-1]])
        assert dialog.chosen_stages() == closure[:-1]
        click_center(dialog.accept_button)
        return dialog.result()

    monkeypatch.setattr(ReprocessDialog, "exec", answer)
    click_center(toast.action_buttons[0])
    # Every step that leaves the work up to date is offered; only those made by an older version say what improved.
    assert seen["stages"] == closure and seen["all_checked"]
    for stage in outdated:
        assert f"{STAGE_DESCRIPTIONS[stage]}\n{STEP_IMPROVEMENTS[stage]}" in seen["lines"]
    for stage in set(closure) - set(outdated):
        assert STAGE_DESCRIPTIONS[stage] in seen["lines"]
    assert requests[-1].stages == tuple(closure[:-1])
    first = step_versions.reprocess_first_steps(closure[:-1])
    assert [job.stage for job in requests[-1].enqueue()] == first
    assert list(requests[-1].expected_stages) == [stage for stage in closure[:-1] if stage not in first]


@needs_ffmpeg
def test_cancelling_the_reprocess_dialog_queues_nothing(opened, qtbot, monkeypatch):
    view, _queue, requests, notices, root = opened
    open_and_show(view, qtbot, root)
    def cancel(dialog: ReprocessDialog) -> int:
        dialog.show()
        click_center(dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel))
        return dialog.result()

    monkeypatch.setattr(ReprocessDialog, "exec", cancel)
    notices[-1][2][0][1]()
    assert requests == []


@needs_ffmpeg
def test_a_work_with_old_outputs_offers_to_reprocess_and_reprocessing_fixes_it(opened, qtbot, monkeypatch):
    view, queue, requests, notices, root = opened
    for stage in STEP_VERSIONS:
        record(root, stage)
    paths = WorkPaths(root)
    notes_file = paths.notes_file("piano-stem")
    notes_file.write_text(json.dumps({"version": 2, "source": "piano-stem", "notes": NOTES, "pedal": []}),
                          encoding="utf-8")
    messages = []
    view.message_posted.connect(messages.append)
    open_and_show(view, qtbot, root)
    # The old notes are not an error: their step shows as outdated and the notice offers to make them again.
    assert not any("notes" in message or "older version" in message for message in messages), messages
    assert view.actions_panel.steps_section.rows["transcribe-tracks"].status_label.text().startswith(
        "Outdated: made ")
    assert "by an older version of the app" in view.actions_panel.steps_section.rows[
        "transcribe-tracks"].status_label.text()
    text, kind, actions = notices[-1]
    required = step_versions.plan_reprocess_sections(paths, view.work_kind, set()).required
    assert kind == "info" and text == f"{len(required)} steps made by an older version or missing"

    window = QWidget()
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.show()
    toast = ToastHost(window).show_message(text, kind, actions=actions)

    def accept(dialog: ReprocessDialog) -> int:
        dialog.show()
        # The old notes, and what the work never had (the analysis of the audio) or depends on them.
        assert "transcribe-tracks" in dialog.checks and "analyze" in dialog.checks
        qtbot.waitUntil(dialog.accept_button.isEnabled, timeout=5000)
        click_center(dialog.accept_button)
        return dialog.result()

    monkeypatch.setattr(ReprocessDialog, "exec", accept)
    click_center(toast.action_buttons[0])
    jobs = requests[-1].enqueue()
    assert "transcribe-tracks" in [job.stage for job in jobs]

    # What the queued step leaves when it runs: the notes again in the current format, and its record.
    queue.cancel_all()
    write_notes_file(notes_file, "piano-stem", NOTES, [])
    record(root, "transcribe-tracks")
    notices.clear()
    open_and_show(view, qtbot, root)
    # Nothing is outdated any more; the steps the work never had are still offered.
    assert [text for text, _kind, _actions in notices if "older version" in text] == []
    assert view.actions_panel.steps_section.rows["transcribe-tracks"].status_label.text().startswith("Done ")
    assert "piano-stem" in view._note_cache


def test_every_step_improvement_has_its_translatable_text():
    assert set(STEP_IMPROVEMENTS) == set(STEP_VERSIONS)
    for stage, version in STEP_VERSIONS.items():
        assert STEP_IMPROVEMENTS[stage] == version.improvement


@needs_ffmpeg
def test_the_score_is_on_demand_and_its_button_still_makes_it(opened, qtbot):
    view, _queue, requests, notices, root = opened
    record(root, "transcribe-tracks", version=0)
    open_and_show(view, qtbot, root)
    row = view.actions_panel.steps_section.rows["score"]
    assert row.status_label.text() == "On demand"
    assert view.actions_panel.steps_section.rows["analyze"].status_label.text() == "Missing"
    # The notice about older versions never offers the score.
    outdated = [report.stage for report in step_versions.outdated_by_version(
        step_versions.report_steps(WorkPaths(root), view.work_kind), set())]
    required = step_versions.plan_reprocess_sections(WorkPaths(root), view.work_kind, set()).required
    assert "score" not in outdated and "score" not in required
    assert notices[-1][0] == f"{len(required)} steps made by an older version or missing"
    QTest.mouseClick(row.button, Qt.MouseButton.LeftButton)
    assert requests[-1].stages == ("score",)
    assert [job.stage for job in requests[-1].enqueue()] == ["score"]


@needs_ffmpeg
def test_other_left_on_demand_is_offered_and_its_button_brings_its_notes_along(opened, qtbot):
    """A work imported with "other" on demand lists that separation as "On demand"; its Do button queues it and the
    request carries the steps that read its tracks, so they join when it ends."""
    view, _queue, requests, _notices, root = opened
    paths = WorkPaths(root)
    # An audible "other" track not split yet.
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, [
        StemEntry("piano", "piano.flac", "m", -20.0), StemEntry("other", "other.flac", "m", -18.0)],
        split_sources=["vocals", "drums"]))
    write_stem_curation(paths, {"piano": -20.0, "other": -18.0})
    for output in pipeline.stage_files(paths, "separate-others")[0]:
        output.unlink(missing_ok=True)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    paths.work_file.write_text(json.dumps({**document, "is_others_separation_wanted": False}), encoding="utf-8")
    open_and_show(view, qtbot, root)
    row = view.actions_panel.steps_section.rows["separate-others"]
    assert row.status_label.text() == "On demand" and row.button.text() == "Do"
    QTest.mouseClick(row.button, Qt.MouseButton.LeftButton)
    assert requests[-1].stages == ("separate-others",)
    assert "transcribe-tracks" in requests[-1].follow_up_stages and "chords" in requests[-1].follow_up_stages
    assert [job.stage for job in requests[-1].enqueue()] == ["separate-others"]


@needs_ffmpeg
def test_the_work_panel_says_where_each_step_ran(qtbot, tmp_path):
    """The device a step's engine reports reaches its record when the job ends, and the Work panel shows it."""
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    queue = idle_queue()
    view = WorkView(queue, settings)
    qtbot.addWidget(view)
    view.resize(1280, 800)
    view.show()
    requests = []
    view.task_requested.connect(requests.append)
    root = make_piano_work(tmp_path / "work")
    record(root, "transcribe-tracks")
    open_and_show(view, qtbot, root)
    QTest.mouseClick(view.actions_panel.steps_section.rows["transcribe-tracks"].button, Qt.MouseButton.LeftButton)
    job = requests[0].enqueue()[0]
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING, timeout=5000)
    process = job_process(queue, job)
    process.print_text(f'{PREFIX}{{"event": "device", "step": "piano:transcribe", "device": "gpu"}}\n')
    record(root, "transcribe-tracks")
    end_job(queue, job)
    qtbot.waitUntil(lambda: job.status == JobStatus.DONE, timeout=5000)
    assert step_versions.read_step_record(WorkPaths(root), "transcribe-tracks").devices == ("gpu",)
    label = view.actions_panel.steps_section.rows["transcribe-tracks"].status_label
    qtbot.waitUntil(lambda: label.text().endswith(" on GPU"), timeout=5000)
    view.shutdown()
