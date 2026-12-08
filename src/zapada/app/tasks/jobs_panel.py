"""Panel de trabajos: una sola columna con los pasos de la obra (pipeline_view.py) y, arriba, una franja
compacta con lo que corre o espera de otras obras; un clic en la franja pasa el panel a esa obra.

Los pasos se actualizan con las señales de la cola; un temporizador de 1 Hz, que corre únicamente con el panel a
la vista y algo en marcha, avanza los tiempos.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from zapada.app.library.import_batch import ImportBatch
from zapada.app.tasks.import_queue_strip import ImportQueueStrip
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.pipeline_view import PipelineView
from zapada.app.tasks.step_labels import stage_label
from zapada.app.ui import theme

TICK_MILLISECONDS = 1000


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def job_work_title(job: Job) -> str:
    if job.work_title:
        return job.work_title
    return job.work_root.name if job.work_root is not None else ""


class OtherWorksStrip(QWidget):
    """Una línea por cada otra obra con algo corriendo o en cola: "Also running: <obra> · <paso> 40%". Las
    corridas terminadas de otras obras no se listan."""

    work_requested = Signal(object, str)

    def __init__(self, queue: JobQueue, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.current_root: Path | None = None
        self.buttons: dict[Path, QPushButton] = {}
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(theme.SPACE_1)
        self.hide()
        queue.job_added.connect(self._refresh_from_signal)
        queue.job_changed.connect(self._refresh_from_signal)
        queue.job_finished.connect(self._refresh_from_signal)
        queue.jobs_removed.connect(lambda _jobs: self.refresh())

    def set_current_root(self, root: Path | None) -> None:
        self.current_root = root
        self.refresh()

    def _refresh_from_signal(self, _job: Job) -> None:
        self.refresh()

    def describe(self, job: Job) -> str:
        title = job_work_title(job)
        step = stage_label(job.stage)
        if job.status == JobStatus.QUEUED:
            return translate("JobsPanel", "Queued: {work} · {step}").format(work=title, step=step)
        fraction = job.overall_fraction() if job.steps else None
        text = translate("JobsPanel", "Also running: {work} · {step}").format(work=title, step=step)
        return text if fraction is None else f"{text} {int(fraction * 100)}%"

    def entries(self) -> dict[Path, Job]:
        """Por obra distinta de la abierta, el trabajo que más cuenta: el que corre antes que el que espera."""
        chosen: dict[Path, Job] = {}
        for job in self.queue.jobs:
            root = job.work_root
            if root is None or root == self.current_root or not job.is_active:
                continue
            current = chosen.get(root)
            if current is None or (current.status == JobStatus.QUEUED and job.status == JobStatus.RUNNING):
                chosen[root] = job
        return chosen

    def refresh(self) -> None:
        chosen = self.entries()
        for root in [root for root in self.buttons if root not in chosen]:
            button = self.buttons.pop(root)
            button.hide()
            button.deleteLater()
        for root, job in chosen.items():
            text = self.describe(job)
            button = self.buttons.get(root)
            if button is None:
                button = QPushButton()
                button.setObjectName("OtherWork")
                button.setFlat(True)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.clicked.connect(lambda _checked=False, root=root: self._request(root))
                self.buttons[root] = button
                self._layout.addWidget(button)
            button.setProperty("title", job_work_title(job))
            if button.text() != text:
                button.setText(text)
                button.setToolTip(translate("JobsPanel", "Show the steps of {work}").format(work=job_work_title(job)))
        self.setVisible(bool(chosen))

    def _request(self, root: Path) -> None:
        button = self.buttons.get(root)
        self.work_requested.emit(root, str(button.property("title")) if button is not None else "")


class JobsPanel(QWidget):
    """Lo que va dentro del dock de trabajos."""

    task_requested = Signal(object)
    import_requested = Signal(object)

    def __init__(self, queue: JobQueue, runner: PipelineRunner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("JobsPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.queue = queue
        self.pipeline_view = PipelineView(queue, runner, queue.clock)
        self.other_works = OtherWorksStrip(queue)
        self.pipeline_view.task_requested.connect(self.task_requested)
        self.pipeline_view.import_requested.connect(self.import_requested)
        self.other_works.work_requested.connect(self.set_work)
        # Márgenes de arriba y abajo justos: abierto con el escenario dividido, el panel entra en una ventana de 1000 px
        # de alto sin agrandarla (los pasos se desplazan dentro de su lista).
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_4, theme.SPACE_2, theme.SPACE_3, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.other_works)
        layout.addWidget(self.pipeline_view, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MILLISECONDS)
        self.timer.timeout.connect(self._tick)
        queue.job_added.connect(self._sync_timer)
        queue.job_finished.connect(self._sync_timer)

    def set_batch(self, batch: ImportBatch) -> None:
        """Muestra arriba la cola de importación (lo que corre y lo que espera, con su "Cancelar")."""
        self.import_queue = ImportQueueStrip(batch)
        self.layout().insertWidget(0, self.import_queue)
        self.import_queue.refresh()

    def set_work(self, root: Path | None, title: str = "") -> None:
        self.pipeline_view.set_work(root, title)
        self.other_works.set_current_root(root)

    def reveal_job(self, job: Job | None, open_log: bool = False) -> None:
        """Muestra el paso de un trabajo, pasando antes el panel a su obra si era otra."""
        if job is None:
            return
        if job.work_root is not None and job.work_root != self.pipeline_view.root:
            self.set_work(job.work_root, job_work_title(job))
        self.pipeline_view.reveal_job(job, open_log)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.pipeline_view.refresh()
        self.other_works.refresh()
        self._sync_timer()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.timer.stop()

    def _sync_timer(self, _job: Job | None = None) -> None:
        if self.isVisible() and self.queue.has_active_jobs():
            self.timer.start()
        else:
            self.timer.stop()

    def _tick(self) -> None:
        if not self.queue.has_active_jobs():
            self.timer.stop()
            return
        self.pipeline_view.tick()
