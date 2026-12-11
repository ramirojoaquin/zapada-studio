"""The first start window of the installed app: it says which graphics card it found and how much the AI engine
downloads and takes on disk, and starts the download on its own (zapada.runtime.engine_setup, as a job of the queue).

"Later" stops the download (what was downloaded stays and the next start resumes it); "Hide" closes the window and the
job goes on in the Jobs panel. Without disk space it says so and does not start. When the job ends the window says
whether the engine runs on the graphics card or on the processor (and why), or shows the error with "Try again".
The app is usable behind it: playback, MIDI and digital scores need no engine.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from zapada.app.tasks.error_messages import error_text
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.ui import theme
from zapada.app.ui.workers import LatestTask
from zapada.runtime import engine_environment, engine_setup

INSTALL_STAGE = "install-engines"
BYTES_PER_GB = 1_000_000_000
BYTES_PER_MB = 1_000_000
PROGRESS_STEPS = 1000

PlanReader = Callable[[], dict]
StateReader = Callable[[], dict | None]


def read_plan() -> dict:
    return engine_setup.make_plan().to_payload()


def format_size(size: int) -> str:
    """Bytes as GB with one decimal (MB below 1 GB), with the decimal separator of the language."""
    locale = QLocale()
    if size >= BYTES_PER_GB:
        return f"{locale.toString(size / BYTES_PER_GB, 'f', 1)} GB"
    return f"{locale.toString(max(1, round(size / BYTES_PER_MB)))} MB"


class EngineSetupDialog(QDialog):
    def __init__(self, queue: JobQueue, parent: QWidget | None = None, plan_reader: PlanReader | None = None,
                 state_reader: StateReader = engine_setup.read_state) -> None:
        super().__init__(parent)
        self.setObjectName("EngineSetupDialog")
        self.setWindowTitle(self.tr("AI engine"))
        self.setMinimumWidth(520)
        self.queue = queue
        self.state_reader = state_reader
        self.job: Job | None = None
        self.plan: dict | None = None
        self.message = QLabel(self.tr("Looking at your computer..."))
        self.message.setWordWrap(True)
        self.message.setObjectName("EngineSetupMessage")
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setObjectName("EngineSetupNotice")
        self.notice.hide()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.later_button = QPushButton(self.tr("Later"))
        self.later_button.setToolTip(self.tr("Stop the download: it resumes the next time Zapada Studio starts"))
        self.later_button.clicked.connect(self.stop_for_later)
        self.hide_button = QPushButton(self.tr("Hide"))
        self.hide_button.setToolTip(self.tr("Keep downloading in the Jobs panel"))
        self.hide_button.clicked.connect(self.accept)
        self.retry_button = QPushButton(self.tr("Try again"))
        self.retry_button.clicked.connect(self.start_install)
        self.retry_button.hide()
        self.close_button = QPushButton(self.tr("Close"))
        self.close_button.clicked.connect(self.accept)
        self.close_button.hide()
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        for button in (self.later_button, self.retry_button, self.hide_button, self.close_button):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(self.message)
        layout.addWidget(self.notice)
        layout.addWidget(self.progress)
        layout.addLayout(buttons)
        self.queue.job_changed.connect(self._on_job_changed)
        self.queue.job_finished.connect(self._on_job_finished)
        self.plan_task = LatestTask("plan the AI engine download", self)
        self.plan_task.finished.connect(self._on_plan)
        self.plan_task.failed.connect(self._on_plan_failed)
        self.plan_task.start(plan_reader or read_plan)

    def _on_plan(self, plan: dict) -> None:
        self.plan = plan
        sizes = {"download": format_size(plan["download_bytes"]), "disk": format_size(plan["installed_bytes"])}
        if plan["backend"] == engine_setup.gpu_probe.CPU:
            text = self.tr("Zapada Studio downloads its AI engine for the processor: {download} to download, "
                           "{disk} on disk.").format(**sizes)
        else:
            text = self.tr("We found your {gpu}. Zapada Studio downloads its AI engine: {download} to download, "
                           "{disk} on disk.").format(gpu=plan["gpu_name"] or plan["backend"].upper(), **sizes)
        self.message.setText(text)
        if plan.get("fallback_reason"):
            self._show_notice(self.cpu_notice(plan["fallback_reason"], plan.get("gpu_name", "")))
        if not plan["has_space"]:
            needed = plan["download_bytes"] + plan["installed_bytes"]
            self._show_notice(self.tr("There is not enough free disk space: {needed} needed, {free} free. Free some "
                                      "space and start Zapada Studio again.").format(
                needed=format_size(needed), free=format_size(plan["free_bytes"])))
            self._show_final_buttons()
            return
        self.start_install()

    def _on_plan_failed(self, message: str) -> None:
        self.message.setText(self.tr("Could not prepare the AI engine download: {error}").format(error=message))
        self._show_final_buttons()

    def cpu_notice(self, reason: str, gpu_name: str) -> str:
        reasons = {
            "old-driver": self.tr("its driver is too old; update it to use the card"),
            "old-gpu": self.tr("it is too old for PyTorch"),
            "no-kfd-access": self.tr("your user is not in the render group"),
            "unsupported-gfx": self.tr("PyTorch has no engine for this AMD family"),
            "check-failed": self.tr("it did not answer the test"),
        }
        return self.tr("We could not use your graphics card {gpu} ({reason}). The engines run on the processor: they "
                       "work the same, only slower.").format(gpu=gpu_name, reason=reasons.get(reason, reason))

    def start_install(self) -> None:
        variant = self.plan["variant"] if self.plan else "auto"
        self.retry_button.hide()
        self.close_button.hide()
        self.later_button.show()
        self.hide_button.show()
        self.progress.setRange(0, PROGRESS_STEPS)
        self.progress.setValue(0)
        self.job = self.queue.enqueue(self.tr("Install the AI engine"), [INSTALL_STAGE, "--variant", variant],
                                      stage=INSTALL_STAGE)

    def stop_for_later(self) -> None:
        if self.job is not None and self.job.is_active:
            self.queue.cancel(self.job)
        self.reject()

    def _on_job_changed(self, job: Job) -> None:
        fraction = job.overall_fraction() if job is self.job else None
        if fraction is not None:
            self.progress.setValue(round(fraction * PROGRESS_STEPS))

    def _on_job_finished(self, job: Job) -> None:
        if job is not self.job:
            return
        if job.status == JobStatus.DONE:
            self.progress.setValue(PROGRESS_STEPS)
            engine_environment.activate()
            state = self.state_reader() or {}
            self.message.setText(self.tr("The AI engine is ready."))
            if state.get("fallback_reason"):
                self._show_notice(self.cpu_notice(state["fallback_reason"], state.get("gpu_name", "")))
            self._show_final_buttons()
        elif job.status == JobStatus.FAILED:
            self.message.setText(self.tr("The AI engine could not be installed: {error}").format(
                error=error_text(job.error)))
            self._show_final_buttons(can_retry=True)

    def _show_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.show()

    def _show_final_buttons(self, can_retry: bool = False) -> None:
        self.later_button.hide()
        self.hide_button.hide()
        self.retry_button.setVisible(can_retry)
        self.close_button.show()
        self.close_button.setDefault(True)
        if self.progress.maximum() == 0:
            self.progress.setRange(0, PROGRESS_STEPS)
            self.progress.setValue(0)

    def closeEvent(self, event) -> None:
        """Closing the window with its title bar keeps the download going in the Jobs panel, like "Hide"."""
        self.plan_task.cancel()
        super().closeEvent(event)

