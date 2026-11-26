"""Pantalla de inicio: biblioteca de obras y diálogos para crear una obra nueva y lanzar el pipeline."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

from piano_lab import library


def format_duration(seconds: float) -> str:
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes}:{rest:02d}"


def describe_entry(entry: library.WorkEntry) -> str:
    kind = "rápida" if entry.is_quick else "proyecto"
    sources = ", ".join(entry.sources) if entry.sources else "sin transcripción"
    return f"{entry.title}\n{kind} · {format_duration(entry.duration)} · {sources}"


@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool


class LibraryView(QWidget):
    open_requested = Signal(object)
    new_from_url_requested = Signal()
    open_local_requested = Signal()
    jobs_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entries: list[library.WorkEntry] = []
        title = QLabel("piano-lab")
        title.setObjectName("title")
        self.work_list = QListWidget()
        self.work_list.setAlternatingRowColors(True)
        self.empty_label = QLabel("No hay obras todavía: creá una desde una URL o abrí un video local.")
        self.empty_label.setObjectName("muted")
        new_button = QPushButton("Nueva desde URL (Ctrl+N)")
        local_button = QPushButton("Abrir video local (Ctrl+O)")
        refresh_button = QPushButton("Actualizar (F5)")
        jobs_button = QPushButton("Trabajos (Ctrl+J)")
        for button in (new_button, local_button, refresh_button, jobs_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        buttons = QHBoxLayout()
        for button in (new_button, local_button, refresh_button, jobs_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.addWidget(title)
        layout.addLayout(buttons)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.work_list, 1)
        new_button.clicked.connect(self.new_from_url_requested)
        local_button.clicked.connect(self.open_local_requested)
        refresh_button.clicked.connect(self.refresh)
        jobs_button.clicked.connect(self.jobs_requested)
        self.work_list.itemActivated.connect(self._open_selected)
        self.work_list.itemDoubleClicked.connect(self._open_selected)

    def refresh(self) -> None:
        self.entries = library.find_works()
        self.work_list.clear()
        for entry in self.entries:
            item = QListWidgetItem(describe_entry(entry))
            item.setData(Qt.ItemDataRole.UserRole, str(entry.root))
            item.setToolTip(str(entry.root))
            self.work_list.addItem(item)
        self.empty_label.setVisible(not self.entries)
        if self.entries:
            self.work_list.setCurrentRow(0)

    def _open_selected(self, item: QListWidgetItem) -> None:
        self.open_requested.emit(Path(item.data(Qt.ItemDataRole.UserRole)))

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.work_list.currentItem() is not None:
            self._open_selected(self.work_list.currentItem())
            return
        super().keyPressEvent(event)


class NewWorkDialog(QDialog):
    """Pide la fuente (URL o archivo), un nombre opcional y si es proyecto o rápida."""

    def __init__(self, source: str = "", is_url: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nueva obra desde URL" if is_url else "Abrir video local")
        self.source_edit = QLineEdit(source)
        self.source_edit.setPlaceholderText("https://www.youtube.com/watch?v=..." if is_url else "/ruta/al/video.mp4")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Vacío: se usa el título del video")
        self.project_radio = QRadioButton("Crear proyecto en ~/projects")
        self.quick_radio = QRadioButton("Rápido, sin proyecto (<ruta local>)")
        self.project_radio.setChecked(True)
        form = QFormLayout()
        form.addRow("URL" if is_url else "Archivo", self.source_edit)
        form.addRow("Nombre", self.name_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.project_radio)
        layout.addWidget(self.quick_radio)
        layout.addWidget(buttons)
        self.setMinimumWidth(520)

    def request(self) -> NewWorkRequest:
        return NewWorkRequest(self.source_edit.text().strip(), self.name_edit.text().strip(), self.quick_radio.isChecked())


class PipelineDialog(QDialog):
    """Ofrece correr el pipeline completo tras bajar el video."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Correr el pipeline")
        self.video_check = QCheckBox("Video con notas que caen")
        self.video_check.setToolTip("Agrega transcribir video y unir con el audio (para videos tipo Synthesia)")
        buttons = QDialogButtonBox()
        run_button = buttons.addButton("Correr pipeline", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Ahora no", QDialogButtonBox.ButtonRole.RejectRole)
        run_button.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"\"{title}\" quedó lista.\nSe transcribe el audio y se analiza el espectrograma."))
        layout.addWidget(self.video_check)
        layout.addWidget(buttons)
        self.setMinimumWidth(440)

    def includes_video(self) -> bool:
        return self.video_check.isChecked()
