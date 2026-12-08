"""Franja del panel de trabajos con la cola de importación (COMP-22): la obra que se está importando y las que esperan
su turno, cada una con "Cancelar", y un "Cancelar todo" que vacía la cola. Solo se ve cuando hay algo."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.library.import_batch import ImportBatch
from zapada.app.library.import_session import NewWorkRequest
from zapada.app.ui import theme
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
        current = self.batch.current_request
        if current is not None:
            self._add_row(translate("ImportQueue", "Importing: {name}").format(name=request_label(current)),
                          self.batch.cancel_current, "CancelCurrentImport")
        for index, request in enumerate(self.batch.waiting):
            self._add_row(translate("ImportQueue", "Waiting: {name}").format(name=request_label(request)),
                          lambda position=index: self.batch.cancel_waiting(position), f"CancelWaitingImport{index}")
        count = len(self.batch.waiting) + (1 if current is not None else 0)
        if count > 1:
            self._layout.addWidget(self.cancel_all_button, 0, Qt.AlignmentFlag.AlignRight)
        self.setVisible(count > 0)

    def _add_row(self, text: str, on_cancel, object_name: str) -> None:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel(text)
        label.setObjectName("Caption")
        label.setToolTip(text)
        button = QPushButton(translate("ImportQueue", "Cancel"))
        button.setObjectName(object_name)
        button.setFlat(True)
        button.clicked.connect(lambda _checked=False: on_cancel())
        row_layout.addWidget(label, 1)
        row_layout.addWidget(button)
        self._layout.addWidget(row)
        self.rows.append(row)
