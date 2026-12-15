"""Job queue doubles: processes that never run a program, so a test decides what each step prints and how it ends,
and the helpers to build queues with them. The scheduling, the protocol and the cancellation are the real ones."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QProcess

from zapada.app.tasks.jobs import Job, JobQueue, process_name
from zapada.runtime import resource_budget

# Exit code of a process ended by SIGTERM or SIGKILL as QProcess reports it with a crash exit.
SIGNAL_EXIT_CODE = 15


class IdleProcess(QProcess):
    """A QProcess that starts nothing: `print_text` makes it write to its output and `end` makes it exit. SIGTERM
    ends it at once, like a step that obeys a cancel."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.command: list[str] = []
        self.terminate_count = 0
        self._output = b""

    def start(self, program: str, arguments: list[str] = (), *_mode) -> None:
        self.command = [program, *arguments]

    def print_text(self, text: str) -> None:
        self._output += text.encode("utf-8")
        self.readyReadStandardOutput.emit()

    def readAllStandardOutput(self) -> QByteArray:
        output, self._output = self._output, b""
        return QByteArray(output)

    def end(self, exit_code: int = 0, status: QProcess.ExitStatus = QProcess.ExitStatus.NormalExit) -> None:
        self.finished.emit(exit_code, status)

    def terminate(self) -> None:
        self.terminate_count += 1
        self.end(SIGNAL_EXIT_CODE, QProcess.ExitStatus.CrashExit)

    def kill(self) -> None:
        self.end(SIGNAL_EXIT_CODE, QProcess.ExitStatus.CrashExit)


class StubbornProcess(IdleProcess):
    """A step that ignores SIGTERM: only `kill` ends it."""

    def terminate(self) -> None:
        self.terminate_count += 1


def idle_queue(**options) -> JobQueue:
    """A queue whose steps start IdleProcess instead of the CLI, on a machine with a GPU unless `has_gpu` says
    otherwise: what it schedules must not depend on the torch installed where the tests run."""
    options.setdefault("create_process", IdleProcess)
    options.setdefault("has_gpu", lambda: True)
    return JobQueue(**options)


def held_queue(**options) -> JobQueue:
    """A queue with no slot for anything: what is queued stays queued."""
    return JobQueue(parallel_setting=lambda: resource_budget.ParallelSetting(resource_budget.MANUAL, 0, 0), **options)


def enqueue_stage(queue: JobQueue, root: Path, stage: str) -> Job:
    return queue.enqueue(stage, [stage, str(root)], root, stage)


def job_process(queue: JobQueue, job: Job) -> IdleProcess:
    """The job's current process: the last one started with its name (a job retried after running out of memory
    starts another one while the previous one waits for its deletion)."""
    processes = queue.findChildren(IdleProcess, process_name(job))
    assert processes, f"job {job.id} ({job.stage}) has no process"
    return processes[-1]


def end_job(queue: JobQueue, job: Job, exit_code: int = 0) -> None:
    job_process(queue, job).end(exit_code)
