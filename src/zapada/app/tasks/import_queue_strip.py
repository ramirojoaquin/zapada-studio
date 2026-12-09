"""Franja del panel de trabajos con la cola de importación (COMP-22): la obra que se está importando y las que esperan
su turno, cada una con su equis para cancelar, y un "Cancelar todo" que vacía la cola. La que corre muestra su barra y su
porcentaje. Solo se ve cuando hay algo."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.library.import_batch import ImportBatch
from zapada.app.library.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.progress_track import ProgressTrack
from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel, IconButton
from zapada.works.media_listing import title_from_url


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def request_label(request: NewWorkRequest) -> str:
    return request.name or title_from_url(request.source) or request.source


class ImportQueueStrip(QWidget):
    """Una fila por obra: la que corre (con "Cancelar") y las que esperan. Se reconstruye entera en cada cambio: la cola
    de importación tiene pocas filas."""

    def __init__(self, batch: ImportBatch, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ImportQueueStrip")
        self.batch = batch
        self.rows: list[QWidget] = []
        self.progress_track: ProgressTrack | None = None
        self.progress_label: QLabel | None = None
        self._session: ImportSession | None = None
        self.cancel_all_button = QPushButton(translate("ImportQueue", "Cancel all"))
        self.cancel_all_button.setObjectName("CancelAllImports")
        self.cancel_all_button.clicked.connect(batch.cancel_all)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(theme.SPACE_1)
        self.hide()
        batch.changed.connect(self.refresh)

    def refresh(self) -> None:
        for row in self.rows:
            self._layout.removeWidget(row)
            row.deleteLater()
        self.rows.clear()
        self._layout.removeWidget(self.cancel_all_button)
        self.cancel_all_button.setParent(None)
        self.progress_track, self.progress_label = None, None
        self._watch_session(self.batch.current)
        current = self.batch.current_request
        if current is not None:
            self._add_row(request_label(current), self.batch.cancel_current, "CancelCurrentImport", is_current=True)
        for index, request in enumerate(self.batch.waiting):
            self._add_row(translate("ImportQueue", "Waiting: {name}").format(name=request_label(request)),
                          lambda position=index: self.batch.cancel_waiting(position), f"CancelWaitingImport{index}")
        count = len(self.batch.waiting) + (1 if current is not None else 0)
        if count > 1:
            self._layout.addWidget(self.cancel_all_button, 0, Qt.AlignmentFlag.AlignRight)
        self.setVisible(count > 0)
        self._update_progress()

    def _watch_session(self, session: ImportSession | None) -> None:
        """Sigue el avance de la importación en curso para mover su barra."""
        if session is self._session:
            return
        if self._session is not None:
            self._session.changed.disconnect(self._update_progress)
        self._session = session
        if session is not None:
            session.changed.connect(self._update_progress)

    def _update_progress(self) -> None:
        if self.progress_track is None or self.progress_label is None or self._session is None:
            return
        fraction = self._session.overall_fraction()
        self.progress_track.set_state(fraction)
        self.progress_label.setText(f"{round(fraction * 100)} %")

    def _add_row(self, text: str, on_cancel, object_name: str, is_current: bool = False) -> None:
        row = QWidget()
        row_layout = QVBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(theme.SPACE_1)
        line = QHBoxLayout()
        label = ElidedLabel(text)
        label.setObjectName("Caption")
        label.setToolTip(text)
        button = IconButton("ph.x", translate("ImportQueue", "Cancel this import"), size=theme.ICON_BUTTON_SIZE - 6)
        button.setObjectName(object_name)
        button.clicked.connect(lambda _checked=False: on_cancel())
        line.addWidget(label, 1)
        if is_current:
            self.progress_label = QLabel()
            self.progress_label.setObjectName("Caption")
            line.addWidget(self.progress_label)
        line.addWidget(button)
        row_layout.addLayout(line)
        if is_current:
            self.progress_track = ProgressTrack()
            row_layout.addWidget(self.progress_track)
        self._layout.addWidget(row)
        self.rows.append(row)
