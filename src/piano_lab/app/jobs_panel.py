"""Panel de trabajos: lista con estado y progreso, y registro (log) del trabajo elegido."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from piano_lab.app import theme
from piano_lab.app.jobs import Job, JobQueue, JobStatus

STATUS_ICONS = {
    JobStatus.QUEUED: "…",
    JobStatus.RUNNING: "▶",
    JobStatus.DONE: "✓",
    JobStatus.FAILED: "✗",
    JobStatus.CANCELLED: "x",
}


def describe_job(job: Job) -> str:
    text = f"{STATUS_ICONS[job.status]}  {job.label}  ·  {job.status.value}"
    if job.status == JobStatus.RUNNING:
        percent = "" if job.fraction is None else f" {job.fraction:.0%}"
        text += f"  ·  {job.step[:60]}{percent}"
    return text


class JobsPanel(QWidget):
    def __init__(self, queue: JobQueue, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.job_list = QListWidget()
        self.job_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setPlaceholderText("El registro del trabajo elegido aparece acá")
        self.cancel_button = QPushButton("Cancelar trabajo")
        self.cancel_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_button = QPushButton("Limpiar terminados")
        self.clear_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        buttons = QHBoxLayout()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.job_list)
        left_layout.addLayout(buttons)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(self.log_view)
        splitter.setSizes([480, 520])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(splitter)
        self._items: dict[int, QListWidgetItem] = {}
        queue.job_changed.connect(self._refresh_job)
        queue.log_appended.connect(self._append_log)
        self.job_list.currentItemChanged.connect(self._show_selected_log)
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.clear_button.clicked.connect(self._clear_finished)

    def _selected_job(self) -> Job | None:
        item = self.job_list.currentItem()
        if item is None:
            return None
        job_id = item.data(Qt.ItemDataRole.UserRole)
        return next((job for job in self.queue.jobs if job.id == job_id), None)

    def _refresh_job(self, job: Job) -> None:
        item = self._items.get(job.id)
        if item is None:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, job.id)
            self.job_list.addItem(item)
            self._items[job.id] = item
            if self.job_list.currentItem() is None:
                self.job_list.setCurrentItem(item)
        item.setText(describe_job(job))
        item.setForeground({
            JobStatus.FAILED: theme.DANGER, JobStatus.DONE: theme.SUCCESS,
            JobStatus.RUNNING: theme.ACCENT, JobStatus.CANCELLED: theme.TEXT_MUTED,
        }.get(job.status, theme.TEXT))

    def _append_log(self, job: Job, text: str) -> None:
        if self._selected_job() is job:
            self.log_view.moveCursor(QTextCursor.MoveOperation.End)
            self.log_view.insertPlainText(text)

    def _show_selected_log(self) -> None:
        job = self._selected_job()
        self.log_view.setPlainText("" if job is None else job.log)

    def _cancel_selected(self) -> None:
        job = self._selected_job()
        if job is not None:
            self.queue.cancel(job)

    def _clear_finished(self) -> None:
        finished = [job for job in self.queue.jobs
                    if job.status in (JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED)]
        for job in finished:
            item = self._items.pop(job.id, None)
            if item is not None:
                self.job_list.takeItem(self.job_list.row(item))
            self.queue.jobs.remove(job)
