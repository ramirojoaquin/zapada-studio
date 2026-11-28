"""Panel de trabajos: a la izquierda el estado del pipeline de una obra (pipeline_view.py) y a la derecha la
actividad, una tarjeta por trabajo o por grupo de pasos, con su barra, sus pasos, el error y el log.

Las tarjetas se actualizan solo con las señales de la cola; un temporizador de 1 Hz, que corre únicamente con
el panel a la vista y algo en marcha, avanza los tiempos transcurridos.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QFrame, QScrollArea, QSplitter, QSplitterHandle, QVBoxLayout, QWidget,
)

from piano_lab.app import theme
from piano_lab.app.controls import ElidedLabel
from piano_lab.app.job_widgets import (
    Card, ColumnHeader, GroupCard, JobCard, JobSection, make_label, set_text, small_button,
)
from piano_lab.app.jobs import Job, JobGroup, JobQueue, JobStatus
from piano_lab.app.live_text import bind_text, bind_tooltip, on_language_change
from piano_lab.app.pipeline_runner import PipelineRunner
from piano_lab.app.pipeline_view import PipelineView

TICK_MILLISECONDS = 1000
STATUS_ORDER = {JobStatus.RUNNING: 0, JobStatus.QUEUED: 1}
PIPELINE_SHARE = 45
ACTIVITY_SHARE = 55
COLUMN_MIN_WIDTH = 360


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def job_work_title(job: Job) -> str:
    if job.work_title:
        return job.work_title
    return job.work_root.name if job.work_root is not None else ""


class ActivityView(QWidget):
    """Historial de trabajos: corriendo, en cola y terminados (lo más nuevo primero)."""

    import_requested = Signal(object)

    def __init__(self, queue: JobQueue, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.cards: dict[tuple[str, int], Card] = {}
        self.count = ElidedLabel()
        self.count.setObjectName("Muted")
        self.clear_button = small_button(lambda: translate("JobsPanel", "Clear finished"), "ph.trash", "ghost")
        bind_tooltip(self.clear_button,
                     lambda: translate("JobsPanel", "Removes the finished jobs and their logs from this list"))
        self.clear_button.clicked.connect(queue.clear_finished)
        self.header = ColumnHeader(lambda: translate("JobsPanel", "ACTIVITY"), self.count, self.clear_button)
        self.list_box = QWidget()
        self.list_layout = QVBoxLayout(self.list_box)
        self.list_layout.setContentsMargins(0, 0, theme.SPACE_2, 0)
        self.list_layout.setSpacing(theme.SPACE_2)
        self.list_layout.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.list_box)
        self.empty = make_label("Muted")
        bind_text(self.empty, lambda: translate("JobsPanel", "Nothing has run yet. Imports, transcriptions and "
                                                "scores show here with their progress."))
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(self.header)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.empty, 1)
        for job in queue.jobs:
            self._add_job(job)
        self._reorder()
        queue.job_added.connect(self._on_job_added)
        queue.job_changed.connect(self._on_job_changed)
        queue.job_finished.connect(self._on_job_finished)
        queue.jobs_removed.connect(self._on_jobs_removed)
        queue.log_appended.connect(self._on_log_appended)
        on_language_change(self, self._retranslate)

    def _retranslate(self) -> None:
        """Los textos de cada tarjeta y el contador se rearman en el idioma nuevo; la cola no se toca."""
        now = self.queue.clock()
        for card in self.cards.values():
            card.refresh(now)
        self._reorder()

    def card_key(self, job: Job) -> tuple[str, int]:
        return ("group", job.group_id) if job.group_id is not None else ("job", job.id)

    def section_for(self, job: Job) -> JobSection | None:
        card = self.cards.get(self.card_key(job))
        if card is None:
            return None
        return next((section for section in card.sections() if section.job is job), None)

    def reveal_job(self, job: Job, open_log: bool = False) -> None:
        section = self.section_for(job)
        if section is None:
            return
        section.reveal(open_log)
        QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(section, 0, theme.SPACE_3))

    def tick(self) -> None:
        now = self.queue.clock()
        for card in self.cards.values():
            if card.property("state") == JobStatus.RUNNING.value:
                card.refresh(now)

    def _add_job(self, job: Job) -> None:
        key = self.card_key(job)
        if key in self.cards:
            return
        group = self.queue.group_of(job)
        card: Card
        if group is not None:
            card = GroupCard(group, job_work_title)
            card.cancel_requested.connect(self.queue.cancel_group)
        else:
            card = JobCard(job, job_work_title)
        for section in card.sections():
            section.cancel_requested.connect(self.queue.cancel)
            section.import_requested.connect(self.import_requested)
        self.cards[key] = card
        card.refresh(self.queue.clock())
        self.list_layout.insertWidget(self.list_layout.count() - 1, card)

    def _on_job_added(self, job: Job) -> None:
        self._add_job(job)
        self._reorder()

    def _on_job_changed(self, job: Job) -> None:
        card = self.cards.get(self.card_key(job))
        if card is None:
            return
        was_running = card.property("state") == JobStatus.RUNNING.value
        card.refresh(self.queue.clock())
        if was_running != (card.property("state") == JobStatus.RUNNING.value):
            self._reorder()

    def _on_job_finished(self, job: Job) -> None:
        self._on_job_changed(job)
        self._reorder()

    def _on_jobs_removed(self, jobs: list[Job]) -> None:
        for key in {self.card_key(job) for job in jobs}:
            card = self.cards.pop(key, None)
            if card is not None:
                card.hide()
                card.deleteLater()
        self._reorder()

    def _on_log_appended(self, job: Job, text: str) -> None:
        section = self.section_for(job)
        if section is not None:
            section.append_log(text)

    def _card_status(self, card: Card) -> JobStatus:
        return card.group.status if isinstance(card, GroupCard) else card.job.status

    def _card_sort_key(self, card: Card) -> tuple[int, float]:
        jobs = card.group.jobs if isinstance(card, GroupCard) else [card.job]
        newest = max(job.id for job in jobs)
        return STATUS_ORDER.get(self._card_status(card), 2), -newest

    def _reorder(self) -> None:
        ordered = sorted(self.cards.values(), key=self._card_sort_key)
        for index, card in enumerate(ordered):
            if self.list_layout.indexOf(card) != index:
                self.list_layout.insertWidget(index, card)
        active = sum(1 for card in ordered if self._card_status(card) in (JobStatus.RUNNING, JobStatus.QUEUED))
        if not ordered:
            count = ""
        elif active:
            count = translate("JobsPanel", "{active} in progress, {total} in total").format(active=active,
                                                                                          total=len(ordered))
        else:
            count = translate("JobsPanel", "{total} finished").format(total=len(ordered))
        set_text(self.count, count)
        self.count.update()
        self.header.refresh_layout()
        self.clear_button.setEnabled(len(ordered) > active)
        self.scroll.setVisible(bool(ordered))
        self.empty.setVisible(not ordered)


class DividerHandle(QSplitterHandle):
    """Manija entre las dos columnas: una línea fina al centro de una calle ancha; con el mouse encima, en acento."""

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        color = theme.ACCENT if self.underMouse() else theme.BORDER
        painter.fillRect(self.width() // 2, 0, 1, self.height(), color)
        painter.end()


class DividerSplitter(QSplitter):
    def createHandle(self) -> QSplitterHandle:
        handle = DividerHandle(self.orientation(), self)
        handle.setAttribute(Qt.WidgetAttribute.WA_Hover)
        return handle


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
        self.activity = ActivityView(queue)
        self.pipeline_view.log_requested.connect(lambda job: self.reveal_job(job, open_log=True))
        self.pipeline_view.task_requested.connect(self.task_requested)
        self.activity.import_requested.connect(self.import_requested)
        self.splitter = DividerSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(theme.SPACE_5)
        self.splitter.addWidget(self.pipeline_view)
        self.splitter.addWidget(self.activity)
        self.pipeline_view.setMinimumWidth(COLUMN_MIN_WIDTH)
        self.activity.setMinimumWidth(COLUMN_MIN_WIDTH)
        self.splitter.setStretchFactor(0, PIPELINE_SHARE)
        self.splitter.setStretchFactor(1, ACTIVITY_SHARE)
        self.has_split_sizes = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.addWidget(self.splitter)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MILLISECONDS)
        self.timer.timeout.connect(self._tick)
        queue.job_added.connect(self._sync_timer)
        queue.job_finished.connect(self._sync_timer)

    def set_work(self, root: Path | None, title: str = "") -> None:
        self.pipeline_view.set_work(root, title)

    def reveal_job(self, job: Job | None, open_log: bool = False) -> None:
        if job is not None:
            self.activity.reveal_job(job, open_log)

    def reveal_group(self, group: JobGroup) -> None:
        if group.jobs:
            self.activity.reveal_job(group.jobs[0])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self.has_split_sizes and self.splitter.width() > 0:
            # La proporción inicial se fija con el ancho real; después manda la manija.
            total = self.splitter.width() - self.splitter.handleWidth()
            first = total * PIPELINE_SHARE // (PIPELINE_SHARE + ACTIVITY_SHARE)
            self.splitter.setSizes([first, total - first])
            self.has_split_sizes = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.pipeline_view.refresh()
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
        self.activity.tick()
        self.pipeline_view.tick()
