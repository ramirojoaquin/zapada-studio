"""Paneles laterales de la vista de obra: marcadores, loops, práctica, audio y acciones de la obra."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from piano_lab.app.jobs import PIPELINE_LABELS
from piano_lab.app.markers_store import MarkersDocument
from piano_lab.app.player import ListeningMode, PlayerController
from piano_lab.app.practice import PracticeSession


def format_precise_time(seconds: float) -> str:
    minutes, remainder = divmod(max(0.0, seconds), 60)
    return f"{int(minutes)}:{remainder:04.1f}"


def make_button(text: str, tooltip: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setToolTip(tooltip)
    return button


def make_list() -> QListWidget:
    list_widget = QListWidget()
    list_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    list_widget.setAlternatingRowColors(True)
    return list_widget


class MarkersPanel(QWidget):
    jump_requested = Signal(float)
    add_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document: MarkersDocument | None = None
        self.marker_list = make_list()
        add_button = make_button("Agregar aquí (M)", "Marcador en la posición actual")
        rename_button = make_button("Renombrar")
        delete_button = make_button("Borrar")
        layout = QVBoxLayout(self)
        layout.addWidget(self.marker_list)
        row = QHBoxLayout()
        for button in (add_button, rename_button, delete_button):
            row.addWidget(button)
        layout.addLayout(row)
        hint = QLabel("Doble clic en un marcador para ir a él.")
        hint.setObjectName("muted")
        layout.addWidget(hint)
        self.downbeat_label = QLabel("0 compases marcados")
        clear_downbeats_button = make_button("Borrar compases", "Borra todos los compases marcados (B los marca, Shift+B deshace)")
        downbeat_row = QHBoxLayout()
        downbeat_row.addWidget(self.downbeat_label, 1)
        downbeat_row.addWidget(clear_downbeats_button)
        layout.addLayout(downbeat_row)
        clear_downbeats_button.clicked.connect(self.clear_downbeats)
        add_button.clicked.connect(self.add_requested)
        rename_button.clicked.connect(self.rename_selected)
        delete_button.clicked.connect(self.delete_selected)
        self.marker_list.itemDoubleClicked.connect(self._jump_to_item)

    def set_document(self, document: MarkersDocument | None) -> None:
        if self.document is not None:
            self.document.changed.disconnect(self.refresh)
        self.document = document
        if document is not None:
            document.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        selected = self._selected_id()
        self.marker_list.clear()
        count = 0 if self.document is None else len(self.document.data.downbeats)
        self.downbeat_label.setText(f"{count} compás marcado" if count == 1 else f"{count} compases marcados")
        if self.document is None:
            return
        for marker in self.document.data.markers:
            item = QListWidgetItem(f"{format_precise_time(marker.time)}   {marker.label or '(sin nombre)'}")
            item.setData(Qt.ItemDataRole.UserRole, marker.id)
            self.marker_list.addItem(item)
            if marker.id == selected:
                self.marker_list.setCurrentItem(item)

    def _selected_id(self) -> str | None:
        item = self.marker_list.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def select_marker(self, marker_id: str) -> None:
        for row in range(self.marker_list.count()):
            if self.marker_list.item(row).data(Qt.ItemDataRole.UserRole) == marker_id:
                self.marker_list.setCurrentRow(row)

    def _jump_to_item(self, item: QListWidgetItem) -> None:
        marker_id = item.data(Qt.ItemDataRole.UserRole)
        if self.document is not None:
            for marker in self.document.data.markers:
                if marker.id == marker_id:
                    self.jump_requested.emit(marker.time)

    def rename_selected(self) -> None:
        marker_id = self._selected_id()
        if marker_id is None or self.document is None:
            return
        current = next(marker.label for marker in self.document.data.markers if marker.id == marker_id)
        label, accepted = QInputDialog.getText(self, "Renombrar marcador", "Nombre:", text=current)
        if accepted:
            self.document.rename_marker(marker_id, label.strip())

    def clear_downbeats(self) -> None:
        if self.document is None or not self.document.data.downbeats:
            return
        answer = QMessageBox.question(
            self, "Borrar compases", f"¿Borrar los {len(self.document.data.downbeats)} compases marcados?"
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.document.clear_downbeats()

    def delete_selected(self) -> None:
        marker_id = self._selected_id()
        if marker_id is not None and self.document is not None:
            self.document.delete_marker(marker_id)


class LoopsPanel(QWidget):
    play_requested = Signal(float, float)
    save_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document: MarkersDocument | None = None
        self.loop_list = make_list()
        save_button = make_button("Guardar loop actual (Shift+L)", "Guarda el loop A-B actual con un nombre")
        play_button = make_button("Reproducir")
        rename_button = make_button("Renombrar")
        delete_button = make_button("Borrar")
        layout = QVBoxLayout(self)
        layout.addWidget(self.loop_list)
        layout.addWidget(save_button)
        row = QHBoxLayout()
        for button in (play_button, rename_button, delete_button):
            row.addWidget(button)
        layout.addLayout(row)
        save_button.clicked.connect(self.save_requested)
        play_button.clicked.connect(self._play_selected)
        rename_button.clicked.connect(self.rename_selected)
        delete_button.clicked.connect(self.delete_selected)
        self.loop_list.itemDoubleClicked.connect(lambda _item: self._play_selected())

    def set_document(self, document: MarkersDocument | None) -> None:
        if self.document is not None:
            self.document.changed.disconnect(self.refresh)
        self.document = document
        if document is not None:
            document.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        selected = self._selected_id()
        self.loop_list.clear()
        if self.document is None:
            return
        for loop in self.document.data.loops:
            text = (f"{format_precise_time(loop.start)} a {format_precise_time(loop.end)}   "
                    f"{loop.label or '(sin nombre)'}")
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, loop.id)
            self.loop_list.addItem(item)
            if loop.id == selected:
                self.loop_list.setCurrentItem(item)

    def _selected_id(self) -> str | None:
        item = self.loop_list.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def _play_selected(self) -> None:
        loop_id = self._selected_id()
        if self.document is None:
            return
        for loop in self.document.data.loops:
            if loop.id == loop_id:
                self.play_requested.emit(loop.start, loop.end)

    def rename_selected(self) -> None:
        loop_id = self._selected_id()
        if loop_id is None or self.document is None:
            return
        current = next(loop.label for loop in self.document.data.loops if loop.id == loop_id)
        label, accepted = QInputDialog.getText(self, "Renombrar loop", "Nombre:", text=current)
        if accepted:
            self.document.rename_loop(loop_id, label.strip())

    def delete_selected(self) -> None:
        loop_id = self._selected_id()
        if loop_id is not None and self.document is not None:
            self.document.delete_loop(loop_id)


class PracticePanel(QWidget):
    def __init__(self, controller: PlayerController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.start_spin = QSpinBox()
        self.start_spin.setRange(25, 100)
        self.start_spin.setSingleStep(5)
        self.start_spin.setValue(50)
        self.start_spin.setSuffix(" %")
        self.step_spin = QSpinBox()
        self.step_spin.setRange(1, 50)
        self.step_spin.setSingleStep(5)
        self.step_spin.setValue(10)
        self.step_spin.setSuffix(" %")
        self.repetitions_spin = QSpinBox()
        self.repetitions_spin.setRange(1, 99)
        self.repetitions_spin.setValue(3)
        self.toggle_button = make_button("Iniciar práctica (P)")
        self.toggle_button.setObjectName("primary")
        self.status_label = QLabel("Marcá un loop A-B (tecla L) y empezá.")
        self.status_label.setWordWrap(True)
        form = QFormLayout()
        form.addRow("Velocidad inicial", self.start_spin)
        form.addRow("Subir cada vez", self.step_spin)
        form.addRow("Repeticiones por paso", self.repetitions_spin)
        explanation = QLabel("La velocidad sube de a un paso cada N vueltas del loop hasta llegar a 100 %.")
        explanation.setObjectName("muted")
        explanation.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(explanation)
        layout.addLayout(form)
        layout.addWidget(self.toggle_button)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        self.toggle_button.clicked.connect(self.toggle)
        controller.practice_changed.connect(self.refresh)
        controller.loop_changed.connect(lambda _a, _b: self.refresh())

    def toggle(self) -> None:
        if self.controller.practice is not None:
            self.controller.stop_practice()
            return
        session = PracticeSession(self.start_spin.value(), self.step_spin.value(), self.repetitions_spin.value())
        if not self.controller.start_practice(session):
            self.status_label.setText("Primero marcá un loop A-B (tecla L, dos veces) o elegí uno guardado.")

    def refresh(self) -> None:
        practice = self.controller.practice
        self.toggle_button.setText("Detener práctica (P)" if practice else "Iniciar práctica (P)")
        if practice is None:
            has_loop = self.controller.has_loop()
            self.status_label.setText("Listo para empezar." if has_loop else "Marcá un loop A-B (tecla L) y empezá.")
        elif practice.is_finished:
            self.status_label.setText("Práctica terminada: completaste todas las repeticiones a 100 %.")
        else:
            self.status_label.setText(
                f"Velocidad {practice.speed_percent} %  ·  repetición {practice.repetition + 1} de "
                f"{practice.repetitions}"
            )


class AudioPanel(QWidget):
    listening_requested = Signal(object)
    balance_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode_combo = QComboBox()
        for mode in ListeningMode:
            self.mode_combo.addItem(mode.value, mode)
        self.balance_slider = QSlider(Qt.Orientation.Horizontal)
        self.balance_slider.setRange(0, 100)
        self.balance_slider.setValue(50)
        self.balance_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.status_label = QLabel("Elegí \"Transcripción\" o \"Ambos\" para oír el MIDI de la fuente elegida.")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("muted")
        balance_labels = QHBoxLayout()
        balance_labels.addWidget(QLabel("Original"))
        balance_labels.addStretch(1)
        balance_labels.addWidget(QLabel("Transcripción"))
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Escuchar"))
        layout.addWidget(self.mode_combo)
        layout.addWidget(QLabel("Balance en \"Ambos\""))
        layout.addWidget(self.balance_slider)
        layout.addLayout(balance_labels)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        self.mode_combo.activated.connect(lambda _index: self.listening_requested.emit(self.mode_combo.currentData()))
        self.balance_slider.valueChanged.connect(lambda value: self.balance_changed.emit(value / 100))

    def set_mode(self, mode: ListeningMode) -> None:
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(mode))

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)


class WorkActionsPanel(QWidget):
    run_step_requested = Signal(str)
    run_pipeline_requested = Signal(bool)
    open_score_requested = Signal()
    import_pdf_requested = Signal()
    convert_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.video_notes_check = QCheckBox("Video con notas que caen")
        self.video_notes_check.setToolTip("Suma transcribir video y unir (fuse) al pipeline completo")
        self.pipeline_button = make_button("Correr pipeline completo")
        self.pipeline_button.setObjectName("primary")
        self.step_buttons: dict[str, QPushButton] = {}
        layout = QVBoxLayout(self)
        layout.addWidget(self.video_notes_check)
        layout.addWidget(self.pipeline_button)
        layout.addWidget(QLabel("Pasos sueltos"))
        for step, label in PIPELINE_LABELS.items():
            button = make_button(label)
            self.step_buttons[step] = button
            button.clicked.connect(lambda _checked=False, name=step: self.run_step_requested.emit(name))
            layout.addWidget(button)
        layout.addWidget(QLabel("Partitura"))
        self.score_button = make_button("Abrir partitura (PDF o MusicXML)",
                                        "Se abre con la aplicación predeterminada del sistema")
        self.import_button = make_button("Importar partitura PDF (OMR)...",
                                         "Convierte un PDF de partitura impresa a MusicXML y MIDI")
        self.convert_button = make_button("Convertir en proyecto...")
        layout.addWidget(self.score_button)
        layout.addWidget(self.import_button)
        layout.addWidget(self.convert_button)
        layout.addStretch(1)
        self.pipeline_button.clicked.connect(
            lambda: self.run_pipeline_requested.emit(self.video_notes_check.isChecked())
        )
        self.score_button.clicked.connect(self.open_score_requested)
        self.import_button.clicked.connect(self.import_pdf_requested)
        self.convert_button.clicked.connect(self.convert_requested)

    def set_is_quick(self, is_quick: bool) -> None:
        self.convert_button.setVisible(is_quick)
