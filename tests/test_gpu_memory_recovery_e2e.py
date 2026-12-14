"""Running out of GPU memory: an AI step that runs out of VRAM while it shares the card is not taken as failed, it goes
back to the queue and runs alone; if it also runs out of memory alone, it is retried once at the next smaller size (the
Mega with half the heads, the memory-saving way); if that also fails, a human message is shown with the raw text in the
details and the row offers to run the step on the CPU or with the Fast quality.

The engine is a script that speaks the progress protocol and exits with the out of memory code (75); the queue runs real
Qt processes and the machine is simulated with a fixed reading."""
from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from zapada.app.i18n import install_language
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.tasks.pipeline_view import StageRow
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
from zapada.errors import EXIT_GPU_MEMORY, GPU_OUT_OF_MEMORY, ErrorInfo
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
    seen = [os.environ.get(name, "") for name in ("ZAPADA_MEMORY_PROFILE", "ZAPADA_MEGA_PASS_SIZE", "ZAPADA_DEVICE")]
    environment.write_text(" ".join(seen))
    runs = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(runs + 1))
    if runs < {failures}:
        reporter.fail(stage, ErrorInfo(GPU_OUT_OF_MEMORY, detail={raw!r}))
        sys.exit(EXIT_GPU_MEMORY)
else:
    deadline = time.monotonic() + {timeout}
    while not release.exists():
        if time.monotonic() > deadline:
            sys.exit(1)
        time.sleep(0.02)
reporter.done(stage)
'''


def make_queue(monkeypatch, tmp_path: Path, failures: int,
               failing_stage: str = "separate-others") -> tuple[JobQueue, Path, list]:
    engine = tmp_path / "fake_engine.py"
    counter = tmp_path / "runs.txt"
    engine.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), counter=str(counter),
                                         release=str(release_file(tmp_path)), failures=failures, raw=RAW_TORCH_TEXT,
                                         failing_stage=failing_stage, environment=str(tmp_path / "environment.txt"),
                                         timeout=RELEASE_TIMEOUT_SECONDS), encoding="utf-8")
    engine.chmod(engine.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(engine)])
    monkeypatch.setattr(jobs_module, "USAGE_SAMPLE_MILLISECONDS", 100)
    recorded: list = []
    queue = JobQueue(parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC),
                     read_machine=lambda: budget.Machine(24000, 32000, 12),
                     has_gpu=lambda: True, read_step_usage=lambda pid: (1000, 1000),
                     record_peak=lambda *arguments: recorded.append(arguments))
    return queue, counter, recorded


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
    return queue.enqueue("Transcribe", ["transcribe-audio", str(tmp_path / "a")], tmp_path / "a", "transcribe-audio")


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
    assert not others.error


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


def test_if_it_also_runs_out_of_memory_alone_it_shows_the_human_message_with_the_raw_text_and_retry(
        qtbot, monkeypatch, tmp_path, spanish):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=5)
    enqueue_neighbor(queue, tmp_path)
    others = enqueue_others(queue, tmp_path)
    release_the_neighbor(qtbot, tmp_path, lambda: others.is_exclusive)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.FAILED
    assert counter.read_text() == "3"
    assert others.error.is_gpu_memory and others.error.detail == RAW_TORCH_TEXT
    message = error_text(others.error)
    assert message.startswith("La GPU se quedó sin memoria")
    row = StageRow("separate-others")
    qtbot.addWidget(row)
    row.show_state(WorkPaths(tmp_path / "b"), StageState("separate-others", StageStatus.MISSING), None, others, "", 0.0)
    assert message in row.status.text()
    assert row.action.text() == "Reintentar" and row.action.isEnabled()


def test_a_step_that_runs_out_of_memory_alone_is_retried_once_at_a_smaller_size_and_not_again(qtbot, monkeypatch,
                                                                                            tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=5)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.FAILED and counter.read_text() == "2"
    assert not others.has_gpu_neighbors and not others.is_exclusive
    assert others.has_retried_smaller and others.is_reduced
    assert others.mega_pass_limit == budget.MEGA_MAX_PASS_SIZE // 2
    profile, pass_size, _ = (tmp_path / "environment.txt").read_text().split(" ")
    assert profile == "reduced" and int(pass_size) == others.mega_pass_limit


def test_the_retry_at_a_smaller_size_ends_without_failing_when_it_fits(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=1)
    others = enqueue_others(queue, tmp_path)
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.DONE and counter.read_text() == "2" and not others.error
    assert others.mega_pass_size <= budget.MEGA_MAX_PASS_SIZE // 2


def test_a_step_with_no_lighter_way_is_not_retried_after_running_out_of_memory(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=5, failing_stage="separate-drums")
    drums = queue.enqueue("Drums", ["separate-drums", str(tmp_path / "b")], tmp_path / "b", "separate-drums")
    wait_for_idle(qtbot, queue)
    assert drums.status == JobStatus.FAILED and not drums.has_retried_smaller
    assert counter.read_text() == "1"


def test_the_run_on_the_cpu_action_runs_the_step_with_the_processor_and_ends_well(qtbot, monkeypatch, tmp_path):
    queue, _, _ = make_queue(monkeypatch, tmp_path, failures=0, failing_stage="separate-stems")
    job = queue.enqueue("Stems", ["separate-stems", str(tmp_path / "b")], tmp_path / "b", "separate-stems",
                        is_forced_cpu=True)
    wait_for_idle(qtbot, queue)
    assert job.status == JobStatus.DONE and job.is_forced_cpu
    assert (tmp_path / "environment.txt").read_text().split(" ")[2] == "cpu"


def test_a_step_that_ends_well_leaves_its_peak_in_what_was_learned(qtbot, monkeypatch, tmp_path):
    queue, _, recorded = make_queue(monkeypatch, tmp_path, failures=0)
    monkeypatch.setattr(jobs_module, "read_audio_seconds", lambda paths: 180.0)
    job = enqueue_neighbor(queue, tmp_path)
    release_the_neighbor(qtbot, tmp_path, lambda: job.peak_vram_mb > 0)
    wait_for_idle(qtbot, queue)
    qtbot.waitUntil(lambda: bool(recorded), timeout=5000)
    assert recorded[0][0] == "transcribe-audio" and recorded[0][1] == 1000 and recorded[0][3] == 180.0
