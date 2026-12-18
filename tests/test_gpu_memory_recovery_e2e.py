"""Running out of memory: a step that runs out of VRAM is not taken as failed. It goes back to the queue, which shows
"Waiting for memory" until the machine has its peak free, and runs it again, each time a lighter way: 1st the same way
(alone, if it shared the card with another AI step), 2nd the next smaller size (the Mega with half the heads, the
memory-saving way) if it has one, then on the CPU. Only if that also runs out is it failed, with a human message and
the raw text in the details.

The engine is a script that speaks the progress protocol and exits with the out of memory code (75); the queue runs real
Qt processes and the machine is simulated with a fixed reading."""
from __future__ import annotations

import stat
import sys
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt

from zapada.app.i18n import install_language
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.jobs_panel import OtherWorksStrip
from zapada.app.tasks.pipeline_view import StageRow
from zapada.errors import GPU_OUT_OF_MEMORY, RAM_OUT_OF_MEMORY
from zapada.runtime import locations
from zapada.runtime import resource_budget as budget
from zapada.works.pipeline import StageState, StageStatus
from zapada.works.work import WorkPaths

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
RAW_TORCH_TEXT = "CUDA out of memory. Tried to allocate 566.00 MiB. GPU 0 has a total capacity of 7.71 GiB"
# How long the simulated engine waits for the test to release it before giving up (so a broken test leaves no process).
RELEASE_TIMEOUT_SECONDS = 60
FAKE_ENGINE = '''#!{python}
"""simulated engine: the failing stage runs out of memory the times `failures` says (counted in a file); any other step
holds the GPU until the test creates the release file, so the order between processes never depends on a sleep."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.errors import EXIT_OUT_OF_MEMORY, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter

stage = sys.argv[1]
reporter = ProgressReporter(sys.stdout)
reporter.plan([PlannedStep(stage)])
reporter.start(stage)
sys.stdout.flush()
counter = Path({counter!r})
release = Path({release!r})
environment = Path({environment!r})
if stage == {failing_stage!r}:
    seen = [os.environ.get(name, "-") for name in ("ZAPADA_MEMORY_PROFILE", "ZAPADA_MEGA_PASS_SIZE", "ZAPADA_DEVICE",
                                                   "ZAPADA_MEGA_PASS_LIMIT")]
    environment.write_text(" ".join(seen))
    runs = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(runs + 1))
    if runs < {failures}:
        reporter.fail(stage, ErrorInfo({code!r}, detail={raw!r}))
        sys.exit(EXIT_OUT_OF_MEMORY)
else:
    deadline = time.monotonic() + {timeout}
    while not release.exists():
        if time.monotonic() > deadline:
            sys.exit(1)
        time.sleep(0.02)
reporter.done(stage)
'''


KEPT_ALIVE: list = []


@pytest.fixture(autouse=True)
def keep_alive():
    """What each test creates (queues, rows, panels) lives until its teardown, in a known order. Without it Python
    destroyed the queue and its widgets when the test function returned, before the events pytest-qt processes after
    the test body: on the macOS runner the worker crashed there (segmentation fault in processEvents)."""
    yield
    for each in reversed(KEPT_ALIVE):
        each.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()
    KEPT_ALIVE.clear()


def make_queue(monkeypatch, tmp_path: Path, failures: int, failing_stage: str = "separate-others",
               machine: list | None = None, code: str = GPU_OUT_OF_MEMORY) -> tuple[JobQueue, Path, list]:
    """`machine`, a one-item list the test can change, is the free memory the queue reads (plenty by default); `code`,
    the memory the failing step runs out of."""
    machine = machine or [budget.Machine(24000, 32000, 12)]
    engine = tmp_path / "fake_engine.py"
    counter = tmp_path / "runs.txt"
    engine.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), counter=str(counter),
                                         release=str(release_file(tmp_path)), failures=failures, raw=RAW_TORCH_TEXT,
                                         failing_stage=failing_stage, code=code,
                                         environment=str(tmp_path / "environment.txt"),
                                         timeout=RELEASE_TIMEOUT_SECONDS), encoding="utf-8")
    engine.chmod(engine.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(engine)])
    monkeypatch.setattr(jobs_module, "USAGE_SAMPLE_MILLISECONDS", 100)
    monkeypatch.setattr(jobs_module, "MEMORY_POLL_MILLISECONDS", 100)
    recorded: list = []
    queue = JobQueue(parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC),
                     read_machine=lambda: machine[0],
                     has_gpu=lambda: True, read_step_usage=lambda pid: (1000, 1000),
                     record_peak=lambda *arguments: recorded.append(arguments))
    KEPT_ALIVE.append(queue)
    return queue, counter, recorded


def seen_environment(tmp_path: Path) -> list[str]:
    """Memory profile, Mega pass size, device and Mega pass limit of the failing step's last run ("-" when unset)."""
    return (tmp_path / "environment.txt").read_text().split(" ")


def release_file(tmp_path: Path) -> Path:
    return tmp_path / "release"


def release_the_neighbor(qtbot, tmp_path: Path, until) -> None:
    """Lets the step that holds the GPU end once `until` holds: the queue already saw what the test checks."""
    qtbot.waitUntil(until, timeout=30000)
    release_file(tmp_path).touch()


def wait_for_idle(qtbot, queue: JobQueue) -> None:
    qtbot.waitUntil(lambda: not queue.has_active_jobs(), timeout=30000)


def enqueue_neighbor(queue: JobQueue, tmp_path: Path):
    """An AI step that holds the GPU until the test releases it."""
    return queue.enqueue("Transcribe", ["transcribe-piano-stem", str(tmp_path / "a")], tmp_path / "a",
                         "transcribe-piano-stem")


def enqueue_others(queue: JobQueue, tmp_path: Path):
    return queue.enqueue("Others", ["separate-others", str(tmp_path / "b")], tmp_path / "b", "separate-others")


@pytest.fixture
def spanish():
    install_language("es")
    yield
    install_language("en")


def test_a_step_out_of_memory_that_shared_the_gpu_is_retried_alone_and_ends_without_failing(qtbot, monkeypatch,
                                                                                          tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=1)
    finished = []
    queue.job_finished.connect(finished.append)
    neighbor = enqueue_neighbor(queue, tmp_path)
    others = enqueue_others(queue, tmp_path)
    release_the_neighbor(qtbot, tmp_path, lambda: others.is_exclusive)
    assert neighbor.status == JobStatus.RUNNING and others.status == JobStatus.QUEUED
    wait_for_idle(qtbot, queue)
    assert [job.status for job in (neighbor, others)] == [JobStatus.DONE, JobStatus.DONE]
    assert JobStatus.FAILED not in [job.status for job in finished]
    assert counter.read_text() == "2"
    assert others.is_exclusive and others.mega_pass_size == budget.MEGA_MAX_PASS_SIZE
    assert not others.error and not others.is_waiting_for_memory


def test_the_retry_waits_for_the_neighbor_and_runs_without_another_ai_step(qtbot, monkeypatch, tmp_path):
    queue, _, _ = make_queue(monkeypatch, tmp_path, failures=1)
    overlaps = []
    queue.job_changed.connect(lambda job: overlaps.append(
        job.is_exclusive and job.status == JobStatus.RUNNING and len(queue.running_jobs()) > 1))
    enqueue_neighbor(queue, tmp_path)
    others = enqueue_others(queue, tmp_path)
    release_the_neighbor(qtbot, tmp_path, lambda: others.is_exclusive)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.DONE and not any(overlaps)


def test_once_out_of_memory_it_runs_again_the_same_way(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=1)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.DONE and counter.read_text() == "2" and not others.error
    assert others.memory_failures == 1 and not others.is_reduced and not others.is_forced_cpu
    profile, _, device, limit = seen_environment(tmp_path)
    assert (profile, device, limit) == ("-", "auto", "-")


def test_twice_out_of_memory_it_runs_at_a_smaller_size_and_ends_without_failing(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=2)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.DONE and counter.read_text() == "3" and not others.error
    assert others.has_retried_smaller and others.is_reduced and not others.is_forced_cpu
    assert others.mega_pass_limit == budget.MEGA_MAX_PASS_SIZE // 2
    profile, pass_size, device, limit = seen_environment(tmp_path)
    assert profile == "reduced" and int(pass_size) == int(limit) == others.mega_pass_limit and device == "auto"


def test_three_times_out_of_memory_on_the_gpu_it_runs_on_the_cpu_and_ends_without_failing(qtbot, monkeypatch,
                                                                                         tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=3)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.DONE and counter.read_text() == "4" and not others.error
    assert others.is_forced_cpu and others.mega_pass_limit is None
    profile, _, device, limit = seen_environment(tmp_path)
    assert (profile, device, limit) == ("-", "cpu", "-")
    row = StageRow("separate-others")
    qtbot.addWidget(row)
    done = StageState("separate-others", StageStatus.DONE, datetime.now())
    row.show_state(WorkPaths(tmp_path / "b"), done, None, None, "", 0.0, others)
    assert not row.cpu_button.isVisible()


def test_if_it_always_runs_out_of_memory_it_fails_after_the_cpu_with_the_human_message_and_retry(
        qtbot, monkeypatch, tmp_path, spanish):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=9)
    enqueue_neighbor(queue, tmp_path)
    others = enqueue_others(queue, tmp_path)
    release_the_neighbor(qtbot, tmp_path, lambda: others.is_exclusive)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.FAILED
    assert counter.read_text() == "4" and others.memory_failures == 4 and others.is_forced_cpu
    assert others.error.is_gpu_memory and others.error.detail == RAW_TORCH_TEXT
    message = error_text(others.error)
    assert message.startswith("La GPU se quedó sin memoria")
    row = StageRow("separate-others")
    qtbot.addWidget(row)
    row.show_state(WorkPaths(tmp_path / "b"), StageState("separate-others", StageStatus.MISSING), None, others, "", 0.0)
    assert message in row.status.text()
    assert row.action.text() == "Reintentar" and row.action.isEnabled()


def test_a_step_with_no_lighter_way_goes_from_the_same_way_to_the_cpu(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=9, failing_stage="separate-drums")
    drums = queue.enqueue("Drums", ["separate-drums", str(tmp_path / "b")], tmp_path / "b", "separate-drums")
    wait_for_idle(qtbot, queue)
    assert drums.status == JobStatus.FAILED and not drums.has_retried_smaller and drums.is_forced_cpu
    assert counter.read_text() == "3"


def wait_for_waiting(qtbot, job: Job) -> None:
    qtbot.waitUntil(lambda: job.is_waiting_for_memory and job.status == JobStatus.QUEUED, timeout=30000)


def show_row(qtbot, tmp_path: Path, job: Job) -> StageRow:
    row = StageRow("separate-drums")
    qtbot.addWidget(row)
    KEPT_ALIVE.append(row)
    row.show_state(WorkPaths(tmp_path / "b"), StageState("separate-drums", StageStatus.MISSING), job, None, "", 0.0)
    return row


def test_the_row_says_waiting_for_memory_until_the_machine_frees_it_and_then_the_step_runs(qtbot, monkeypatch,
                                                                                          tmp_path):
    machine = [budget.Machine(24000, 32000, 12)]
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=1, failing_stage="separate-drums",
                                   machine=machine)
    drums = queue.enqueue("Drums", ["separate-drums", str(tmp_path / "b")], tmp_path / "b", "separate-drums")
    qtbot.waitUntil(lambda: drums.status == JobStatus.RUNNING)
    machine[0] = budget.Machine(300, 32000, 12)
    wait_for_waiting(qtbot, drums)
    row = show_row(qtbot, tmp_path, drums)
    row.show()
    assert row.status.text() == "Waiting for memory" and "on its own" in row.status.toolTip()
    panel = OtherWorksStrip(queue)
    qtbot.addWidget(panel)
    KEPT_ALIVE.append(panel)
    assert panel.describe(drums).startswith("Waiting for memory: ")
    qtbot.wait(400)
    assert drums.status == JobStatus.QUEUED and counter.read_text() == "1"
    machine[0] = budget.Machine(24000, 32000, 12)
    wait_for_idle(qtbot, queue)
    assert drums.status == JobStatus.DONE and counter.read_text() == "2" and not drums.is_waiting_for_memory
    done = StageState("separate-drums", StageStatus.DONE, datetime.now())
    row.show_state(WorkPaths(tmp_path / "b"), done, None, None, "", 0.0, drums)
    assert row.status.text() != "Waiting for memory"


def test_a_step_waiting_for_memory_is_cancelled_with_a_click_and_does_not_run_again(qtbot, monkeypatch, tmp_path):
    machine = [budget.Machine(24000, 32000, 12)]
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=1, failing_stage="separate-drums",
                                   machine=machine)
    drums = queue.enqueue("Drums", ["separate-drums", str(tmp_path / "b")], tmp_path / "b", "separate-drums")
    qtbot.waitUntil(lambda: drums.status == JobStatus.RUNNING)
    machine[0] = budget.Machine(300, 32000, 12)
    wait_for_waiting(qtbot, drums)
    row = show_row(qtbot, tmp_path, drums)
    row.cancel_requested.connect(queue.cancel)
    row.show()
    assert row.action.isVisible() and row.action.isEnabled()
    qtbot.mouseClick(row.action, Qt.MouseButton.LeftButton)
    assert drums.status == JobStatus.CANCELLED and not drums.is_waiting_for_memory
    machine[0] = budget.Machine(24000, 32000, 12)
    qtbot.wait(400)
    assert counter.read_text() == "1" and not queue.has_active_jobs()


def test_the_run_on_the_cpu_action_runs_the_step_with_the_processor_and_ends_well(qtbot, monkeypatch, tmp_path):
    queue, _, _ = make_queue(monkeypatch, tmp_path, failures=0, failing_stage="separate-stems")
    job = queue.enqueue("Stems", ["separate-stems", str(tmp_path / "b")], tmp_path / "b", "separate-stems",
                        is_forced_cpu=True)
    wait_for_idle(qtbot, queue)
    assert job.status == JobStatus.DONE and job.is_forced_cpu
    assert seen_environment(tmp_path)[2] == "cpu"


def test_a_step_that_ends_well_leaves_its_peak_in_what_was_learned(qtbot, monkeypatch, tmp_path):
    queue, _, recorded = make_queue(monkeypatch, tmp_path, failures=0)
    monkeypatch.setattr(jobs_module, "read_audio_seconds", lambda paths: 180.0)
    job = enqueue_neighbor(queue, tmp_path)
    release_the_neighbor(qtbot, tmp_path, lambda: job.peak_vram_mb > 0)
    wait_for_idle(qtbot, queue)
    qtbot.waitUntil(lambda: bool(recorded), timeout=5000)
    assert recorded[0][0] == "transcribe-piano-stem" and recorded[0][1] == 1000 and recorded[0][3] == 180.0


def test_a_gpu_step_out_of_ram_waits_and_runs_lighter_but_never_moves_to_the_cpu(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=9, code=RAM_OUT_OF_MEMORY)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.FAILED and others.error.code == RAM_OUT_OF_MEMORY
    assert counter.read_text() == "3" and others.has_retried_smaller and not others.is_forced_cpu
    assert seen_environment(tmp_path)[2] == "auto"


def test_a_gpu_step_out_of_ram_twice_ends_well_at_its_smaller_size_on_the_gpu(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=2, code=RAM_OUT_OF_MEMORY)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.DONE and counter.read_text() == "3"
    assert others.is_reduced and not others.is_forced_cpu


def test_a_step_that_fails_leaves_its_log_with_every_attempt(qtbot, monkeypatch, tmp_path):
    queue, _, _ = make_queue(monkeypatch, tmp_path, failures=9, failing_stage="lyrics")
    lyrics = queue.enqueue("Lyrics", ["lyrics", str(tmp_path / "b")], tmp_path / "b", "lyrics")
    wait_for_idle(qtbot, queue)
    assert lyrics.status == JobStatus.FAILED
    logs = sorted(locations.logs_dir().glob("lyrics-*.log"))
    assert [log.name for log in logs] == [lyrics.log_file.path.name]
    text = logs[0].read_text(encoding="utf-8")
    assert text.count("Out of memory (gpu-out-of-memory") == lyrics.memory_failures - 1
    assert "starts" in text and "failed (exit code 75)" in text and RAW_TORCH_TEXT in text
