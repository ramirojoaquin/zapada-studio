"""Cola de trabajos en segundo plano: cada paso del pipeline corre como subproceso de run.sh (QProcess)."""
from __future__ import annotations

import itertools
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QT_TRANSLATE_NOOP, Signal

logger = logging.getLogger(__name__)

RUN_SCRIPT = Path(__file__).resolve().parents[3] / "run.sh"
PROGRESS_LINE = re.compile(r"^(?P<step>.+?) \((?P<percent>\d+)%\)$")
LOG_LIMIT_CHARACTERS = 200_000


class JobStatus(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Job:
    id: int
    label: str
    arguments: list[str]
    work_root: Path | None = None
    status: JobStatus = JobStatus.QUEUED
    step: str = ""
    fraction: float | None = None
    log: str = ""
    exit_code: int | None = None
    on_finished_note: str = field(default="", repr=False)


PIPELINE_LABELS = {
    "transcribe-audio": QT_TRANSLATE_NOOP("Pipeline", "Transcribe audio"),
    "analyze": QT_TRANSLATE_NOOP("Pipeline", "Analyze (spectrogram)"),
    "transcribe-video": QT_TRANSLATE_NOOP("Pipeline", "Transcribe video (falling notes)"),
    "fuse": QT_TRANSLATE_NOOP("Pipeline", "Fuse video and audio"),
    "score": QT_TRANSLATE_NOOP("Pipeline", "Generate score (draft)"),
}


STATUS_LABELS = {
    JobStatus.QUEUED: QT_TRANSLATE_NOOP("Jobs", "Queued"),
    JobStatus.RUNNING: QT_TRANSLATE_NOOP("Jobs", "Running"),
    JobStatus.DONE: QT_TRANSLATE_NOOP("Jobs", "Done"),
    JobStatus.FAILED: QT_TRANSLATE_NOOP("Jobs", "Failed"),
    JobStatus.CANCELLED: QT_TRANSLATE_NOOP("Jobs", "Cancelled"),
}


def pipeline_label(step: str) -> str:
    return QCoreApplication.translate("Pipeline", PIPELINE_LABELS[step])


def status_label(status: JobStatus) -> str:
    return QCoreApplication.translate("Jobs", STATUS_LABELS[status])


def pipeline_steps(include_video: bool) -> list[str]:
    """Pasos del pipeline en orden: el audio primero para tener piano roll cuanto antes."""
    steps = ["transcribe-audio", "analyze"]
    if include_video:
        steps += ["transcribe-video", "fuse"]
    return steps


def parse_progress_line(line: str) -> tuple[str, float | None]:
    """Interpreta 'Paso (45%)' de fetch; cualquier otra línea es solo el paso en curso."""
    match = PROGRESS_LINE.match(line.strip())
    if match:
        return match["step"], int(match["percent"]) / 100
    return line.strip(), None


class JobQueue(QObject):
    """Ejecuta un trabajo a la vez (la GPU se comparte), en el orden en que se encolan."""

    job_changed = Signal(object)
    job_finished = Signal(object)
    log_appended = Signal(object, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.jobs: list[Job] = []
        self._counter = itertools.count(1)
        self._process: QProcess | None = None
        self._current: Job | None = None

    def enqueue(self, label: str, arguments: list[str], work_root: Path | None = None) -> Job:
        job = Job(id=next(self._counter), label=label, arguments=arguments, work_root=work_root)
        self.jobs.append(job)
        self.job_changed.emit(job)
        self._start_next()
        return job

    def has_active_jobs(self) -> bool:
        return any(job.status in (JobStatus.QUEUED, JobStatus.RUNNING) for job in self.jobs)

    def cancel(self, job: Job) -> None:
        if job.status == JobStatus.QUEUED:
            job.status = JobStatus.CANCELLED
            self.job_changed.emit(job)
        elif job.status == JobStatus.RUNNING and self._process is not None:
            job.status = JobStatus.CANCELLED
            self._process.terminate()

    def cancel_all(self) -> None:
        for job in list(self.jobs):
            self.cancel(job)

    def _start_next(self) -> None:
        if self._current is not None:
            return
        queued = next((job for job in self.jobs if job.status == JobStatus.QUEUED), None)
        if queued is None:
            return
        self._current = queued
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(self._read_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        queued.status = JobStatus.RUNNING
        self.job_changed.emit(queued)
        logger.info("Trabajo %s: %s %s", queued.id, RUN_SCRIPT, queued.arguments)
        process.start(str(RUN_SCRIPT), queued.arguments)

    def _read_output(self) -> None:
        if self._process is None or self._current is None:
            return
        job = self._current
        text = bytes(self._process.readAllStandardOutput().data()).decode("utf-8", errors="replace")
        job.log = (job.log + text)[-LOG_LIMIT_CHARACTERS:]
        for line in text.replace("\r", "\n").splitlines():
            if line.strip():
                step, fraction = parse_progress_line(line)
                job.step = step
                if fraction is not None:
                    job.fraction = fraction
        self.log_appended.emit(job, text)
        self.job_changed.emit(job)

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and self._current is not None:
            job = self._current
            failure = QCoreApplication.translate("Jobs", "Could not start {script}").format(script=RUN_SCRIPT)
            job.log += f"\n{failure}\n"
            logger.error("No se pudo iniciar el trabajo %s (%s)", job.id, RUN_SCRIPT)
            self._finish(job, JobStatus.FAILED, exit_code=None)

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        if self._current is None:
            return
        job = self._current
        self._read_output()
        if job.status == JobStatus.CANCELLED:
            self._finish(job, JobStatus.CANCELLED, exit_code)
        elif exit_code == 0:
            job.fraction = 1.0
            self._finish(job, JobStatus.DONE, exit_code)
        else:
            logger.error("El trabajo %s (%s) terminó con código %s", job.id, job.label, exit_code)
            self._finish(job, JobStatus.FAILED, exit_code)

    def _finish(self, job: Job, status: JobStatus, exit_code: int | None) -> None:
        job.status = status
        job.exit_code = exit_code
        process, self._process, self._current = self._process, None, None
        if process is not None:
            process.deleteLater()
        self.job_changed.emit(job)
        self.job_finished.emit(job)
        self._start_next()
