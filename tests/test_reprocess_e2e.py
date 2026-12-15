"""One Reprocess brings a work made by an older version fully up to date: real clicks on the notice and the dialog of
the main window, the real job queue and task coordinator, and fake engines that mark their step done (and the steps
that read it outdated, as new outputs do on disk)."""
from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime

import pytest
from job_queue_double import IdleProcess, job_process
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from test_work_actions_e2e import make_piano_work

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui.toasts import Toast
from zapada.app.work import work_actions
from zapada.app.work.reprocess_dialog import ReprocessDialog
from zapada.progress import PREFIX
from zapada.runtime import resource_budget
from zapada.works import input_fingerprints, pipeline, step_versions
from zapada.works.media import MediaKind
from zapada.works.pipeline import OUTDATED_FORMAT, Resource, StageState, StageStatus
from zapada.works.step_versions import OUTDATED_STEP_VERSION, STEP_VERSIONS, StepReport

pytestmark = [pytest.mark.usefixtures("english"),
              pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")]

DONE, MISSING, OUTDATED = StageStatus.DONE, StageStatus.MISSING, StageStatus.OUTDATED
# A work made before 0.3.0, as the QA run found it: older tracks, steps of older versions, steps it never ran.
WORK_BEFORE_0_3_0 = {"separate-stems": (OUTDATED, "input-changed"), "analyze": (OUTDATED, OUTDATED_STEP_VERSION),
                     "beats": (OUTDATED, OUTDATED_STEP_VERSION), "curate-stems": (OUTDATED, OUTDATED_FORMAT),
                     "separate-vocals": (OUTDATED, "input-changed"), "separate-drums": (MISSING, ""),
                     "separate-others": (OUTDATED, OUTDATED_FORMAT), "analyze-tracks": (MISSING, ""),
                     "transcribe-tracks": (MISSING, ""), "chords": (MISSING, ""), "structure": (MISSING, ""),
                     "lyrics": (StageStatus.NOT_APPLICABLE, ""),
                     "transcribe-piano-stem": (StageStatus.NOT_APPLICABLE, "")}


class FakeWork:
    """The state of every step, kept in memory instead of read from the outputs on disk."""

    def __init__(self, changes: dict) -> None:
        self.states = {stage.id: StageState(stage.id, DONE, datetime.now()) for stage in pipeline.STAGES}
        self.states["score"] = StageState("score", MISSING)
        for stage, (status, reason) in changes.items():
            self.states[stage] = StageState(stage, status, datetime.now() if status == OUTDATED else None,
                                            outdated_reason=reason)
        self.devices: dict[str, str] = {}

    def derive_states(self, _paths, _kind=MediaKind.VIDEO, *_arguments, **_options) -> dict[str, StageState]:
        return dict(self.states)

    def derive_state(self, _paths, stage, *_arguments, **_options) -> StageState:
        return self.states[stage]

    def needs_follow_up(self, _paths, stage) -> bool:
        return self.states[stage].status in (MISSING, OUTDATED)

    def report_steps(self, _paths, _kind=MediaKind.VIDEO) -> list[StepReport]:
        states = [self.states[stage] for stage in STEP_VERSIONS]
        return [StepReport(state.stage, state.status, state.produced_at, "", state.outdated_reason, "",
                           pipeline.STAGES_BY_ID[state.stage].is_on_demand)
                for state in states if state.status != StageStatus.NOT_APPLICABLE]

    def run(self, stage: str) -> str:
        """What a real run leaves: its step done, and the done steps that read it older than their new input."""
        self.states[stage] = StageState(stage, DONE, datetime.now())
        for later in pipeline.downstream_stages(stage):
            if self.states[later].status == DONE and not pipeline.STAGES_BY_ID[later].is_on_demand:
                self.states[later] = StageState(later, OUTDATED, datetime.now(), outdated_reason="input-changed")
        device = "gpu" if pipeline.STAGES_BY_ID[stage].resource == Resource.GPU else "cpu"
        self.devices[stage] = device
        return device


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    work = FakeWork(WORK_BEFORE_0_3_0)
    monkeypatch.setattr(pipeline, "derive_stage_states", work.derive_states)
    monkeypatch.setattr(pipeline, "derive_stage_state", work.derive_state)
    monkeypatch.setattr(pipeline, "needs_follow_up", work.needs_follow_up)
    monkeypatch.setattr(step_versions, "report_steps", work.report_steps)
    monkeypatch.setattr(work_actions, "report_steps", work.report_steps)
    settings = AppSettings(QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    queue = window.queue
    queue.create_process = IdleProcess
    queue._read_has_gpu, queue._has_gpu = (lambda: True), None
    queue.parallel_setting = lambda: resource_budget.MANUAL_DEFAULT
    queue.read_parts_resource = lambda _root, _is_redo: Resource.GPU
    window.resize(1400, 900)
    window.show()
    window.fake_work = work
    yield window
    queue.cancel_all()


def run_the_queue(window, qtbot) -> list[str]:
    """Plays the engines: each running job reports its device and ends well, until nothing is queued or running."""
    queue, ran = window.queue, []

    def is_busy() -> bool:
        return (any(job.status in (JobStatus.QUEUED, JobStatus.RUNNING) for job in queue.jobs)
                or any(session.is_active for session in window.tasks.sessions))

    while is_busy():
        qtbot.waitUntil(lambda: any(job.status == JobStatus.RUNNING for job in queue.jobs) or not is_busy(),
                        timeout=5000)
        for job in [job for job in queue.jobs if job.status == JobStatus.RUNNING]:
            device = window.fake_work.run(job.stage)
            process = job_process(queue, job)
            process.print_text(PREFIX + json.dumps({"event": "device", "step": "run", "device": device}) + "\n")
            process.end(0)
            ran.append(job.stage)
        qtbot.wait(20)
    return ran


def test_one_reprocess_click_leaves_every_step_done(window, qtbot, tmp_path, monkeypatch):
    compared_on = []

    def has_changed_inputs(paths, stage) -> bool:
        compared_on.append(threading.current_thread())
        return True

    monkeypatch.setattr(input_fingerprints, "has_changed_inputs", has_changed_inputs)
    root = make_piano_work(tmp_path / "work")
    requests = []
    window.work_view.task_requested.connect(requests.append)
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    toast = next(toast for toast in window.toasts.findChildren(Toast)
                 if [button.text() for button in toast.action_buttons] == ["Reprocess"])

    def accept(dialog: ReprocessDialog) -> int:
        dialog.show()
        qtbot.waitUntil(dialog.accept_button.isEnabled, timeout=5000)
        QTest.mouseClick(dialog.accept_button, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(dialog.accept_button.width() // 2, dialog.accept_button.height() // 2))
        return dialog.result()

    monkeypatch.setattr(ReprocessDialog, "exec", accept)
    button = toast.action_buttons[0]
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(button.width() // 2, button.height() // 2))
    assert len(requests) == 1
    ran = run_the_queue(window, qtbot)

    work = window.fake_work
    assert ran.index("curate-stems") < ran.index("separate-others") < ran.index("transcribe-tracks")
    not_done = {stage: state.status for stage, state in work.states.items()
                if state.status not in (DONE, StageStatus.NOT_APPLICABLE)}
    assert not_done == {"score": MISSING}
    assert pipeline.plan_remaining(work.states, set()).steps == []
    assert step_versions.plan_reprocess(root, MediaKind.AUDIO, set()) == []
    assert len(requests) == 1
    assert all(job.status == JobStatus.DONE for job in window.queue.jobs)
    assert {job.stage for job in window.queue.jobs if job.steps} <= set(work.devices)
    # What the steps read is compared (audio hashed) after each step ends, never on the interface thread.
    assert compared_on and threading.main_thread() not in compared_on
