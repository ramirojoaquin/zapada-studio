"""Paneles de la barra lateral de la obra: marcadores, loops, práctica, audio y acciones de la obra."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSlider, QSpinBox, QStackedLayout, QVBoxLayout, QWidget,
)

from piano_lab.app import theme
from piano_lab.app.icons import icon
from piano_lab.app.live_text import Text, bind_call, bind_text, bind_tooltip, on_language_change
from piano_lab.app.markers_store import MarkersDocument
from piano_lab.app.player import DEFAULT_MIX_BALANCE, PlayerController
from piano_lab.app.practice import DEFAULT_REPETITIONS, DEFAULT_START_PERCENT, DEFAULT_STEP_PERCENT, PracticeSession
from piano_lab.app.reset_default import enable_reset_on_right_click
from piano_lab.app.step_labels import stage_label
from piano_lab.app.transport import format_precise_time

STEP_ICONS = {
    "transcribe-audio": "ph.music-notes", "analyze": "ph.waves", "transcribe-video": "ph.film-strip",
    "fuse": "ph.intersect", "score": "ph.file-pdf",
}
SINGLE_STEPS = tuple(STEP_ICONS)


def make_button(text: Text, tooltip: Text = "", icon_name: str = "", variant: str = "") -> QPushButton:
    button = QPushButton()
    bind_text(button, text)
    bind_tooltip(button, tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        is_primary = variant == "primary"
        color = theme.ON_ACCENT if is_primary else theme.TEXT_MUTED
        button.setIcon(icon(icon_name, color, theme.ON_ACCENT if is_primary else theme.TEXT))
        button.setIconSize(QSize(16, 16))
    if variant:
        button.setProperty("variant", variant)
    return button


def make_list() -> QListWidget:
    list_widget = QListWidget()
    list_widget.setObjectName("PanelList")
    list_widget.setUniformItemSizes(True)
    return list_widget


def make_label(text: Text) -> QLabel:
    label = QLabel()
    bind_text(label, text)
    return label


def make_caption(text: Text, object_name: str = "Muted") -> QLabel:
    label = QLabel()
    bind_text(label, text)
    label.setObjectName(object_name)
    label.setWordWrap(True)
    return label


class ListWithEmptyState(QWidget):
    """Lista que, vacía, muestra en su lugar un ícono y un texto centrados."""

    def __init__(self, list_widget: QListWidget, icon_name: str, text: Text, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.list_widget = list_widget
        empty = QWidget()
        empty.setObjectName("EmptyState")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setSpacing(theme.SPACE_2)
        empty_layout.addStretch(1)
        icon_label = QLabel()
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(icon(icon_name, theme.TEXT_FAINT).pixmap(QSize(32, 32)))
        self.text_label = make_caption(text)
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(icon_label)
        empty_layout.addWidget(self.text_label)
        empty_layout.addStretch(1)
        self.stack = QStackedLayout(self)
        self.stack.addWidget(list_widget)
        self.stack.addWidget(empty)

    def set_empty(self, is_empty: bool) -> None:
        self.stack.setCurrentIndex(1 if is_empty else 0)

    def is_empty_shown(self) -> bool:
        return self.stack.currentIndex() == 1


def panel_layout(widget: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_4, theme.SPACE_4)
    layout.setSpacing(theme.SPACE_2)
    return layout


class MarkersPanel(QWidget):
    jump_requested = Signal(float)
    add_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document: MarkersDocument | None = None
        self.marker_list = make_list()
        add_button = make_button(lambda: self.tr("Add here"),
                                 lambda: self.tr("Marker at the current position  (M)"), "ph.plus", "primary")
        rename_button = make_button(lambda: self.tr("Rename"), "", "ph.pencil-simple")
        delete_button = make_button(lambda: self.tr("Delete"), "", "ph.trash")
        layout = panel_layout(self)
        self.list_area = ListWithEmptyState(
            self.marker_list, "ph.flag", lambda: self.tr("No markers yet. Press M while playing to drop one.")
        )
        layout.addWidget(self.list_area, 1)
        layout.addWidget(add_button)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        for button in (rename_button, delete_button):
            row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(make_caption(lambda: self.tr("Double click a marker to jump to it."), "Caption"))
        layout.addSpacing(theme.SPACE_3)
        layout.addWidget(make_caption(lambda: self.tr("BARS"), "SectionTitle"))
        self.downbeat_label = QLabel()
        clear_downbeats_button = make_button(
            lambda: self.tr("Clear bars"), lambda: self.tr("Delete every marked bar (B marks one, Shift+B undoes)"),
            "ph.x"
        )
        downbeat_row = QHBoxLayout()
        downbeat_row.addWidget(self.downbeat_label, 1)
        downbeat_row.addWidget(clear_downbeats_button)
        layout.addLayout(downbeat_row)
        clear_downbeats_button.clicked.connect(self.clear_downbeats)
        add_button.clicked.connect(self.add_requested)
        rename_button.clicked.connect(self.rename_selected)
        delete_button.clicked.connect(self.delete_selected)
        self.marker_list.itemDoubleClicked.connect(self._jump_to_item)
        self.refresh()
        on_language_change(self, self.refresh)

    def set_document(self, document: MarkersDocument | None) -> None:
        if self.document is not None:
            self.document.changed.disconnect(self.refresh)
        self.document = document
        if document is not None:
            document.changed.connect(self.refresh)
        self.refresh()

    def downbeat_text(self, count: int) -> str:
        return self.tr("1 bar marked") if count == 1 else self.tr("{count} bars marked").format(count=count)

    def refresh(self) -> None:
        selected = self._selected_id()
        self.marker_list.clear()
        count = 0 if self.document is None else len(self.document.data.downbeats)
        self.downbeat_label.setText(self.downbeat_text(count))
        markers = [] if self.document is None else self.document.data.markers
        self.list_area.set_empty(not markers)
        for marker in markers:
            item = QListWidgetItem(f"{format_precise_time(marker.time)}   {marker.label or self.tr('(untitled)')}")
            item.setIcon(icon("ph.flag", theme.ACCENT))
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
        label, accepted = QInputDialog.getText(self, self.tr("Rename marker"), self.tr("Name:"), text=current)
        if accepted:
            self.document.rename_marker(marker_id, label.strip())

    def clear_downbeats(self) -> None:
        if self.document is None or not self.document.data.downbeats:
            return
        answer = QMessageBox.question(
            self, self.tr("Clear bars"),
            self.tr("Delete the {count} marked bars?").format(count=len(self.document.data.downbeats)),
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
        save_button = make_button(lambda: self.tr("Save current loop"),
                                  lambda: self.tr("Save the current A-B loop with a name  (Shift+L)"),
                                  "ph.plus", "primary")
        play_button = make_button(lambda: self.tr("Play"), "", "ph.play")
        rename_button = make_button(lambda: self.tr("Rename"), "", "ph.pencil-simple")
        delete_button = make_button(lambda: self.tr("Delete"), "", "ph.trash")
        layout = panel_layout(self)
        self.list_area = ListWithEmptyState(
            self.loop_list, "ph.repeat", lambda: self.tr("No saved loops. Set A and B (L key) and save it here.")
        )
        layout.addWidget(self.list_area, 1)
        layout.addWidget(save_button)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        for button in (play_button, rename_button, delete_button):
            row.addWidget(button)
        layout.addLayout(row)
        save_button.clicked.connect(self.save_requested)
        play_button.clicked.connect(self._play_selected)
        rename_button.clicked.connect(self.rename_selected)
        delete_button.clicked.connect(self.delete_selected)
        self.loop_list.itemDoubleClicked.connect(lambda _item: self._play_selected())
        self.refresh()
        on_language_change(self, self.refresh)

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
        loops = [] if self.document is None else self.document.data.loops
        self.list_area.set_empty(not loops)
        for loop in loops:
            item = QListWidgetItem(self.tr("{start} to {end}   {label}").format(
                start=format_precise_time(loop.start), end=format_precise_time(loop.end),
                label=loop.label or self.tr("(untitled)"),
            ))
            item.setIcon(icon("ph.repeat", theme.SUCCESS))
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
        label, accepted = QInputDialog.getText(self, self.tr("Rename loop"), self.tr("Name:"), text=current)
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
        self.start_spin.setValue(DEFAULT_START_PERCENT)
        self.start_spin.setSuffix(" %")
        self.step_spin = QSpinBox()
        self.step_spin.setRange(1, 50)
        self.step_spin.setSingleStep(5)
        self.step_spin.setValue(DEFAULT_STEP_PERCENT)
        self.step_spin.setSuffix(" %")
        self.repetitions_spin = QSpinBox()
        self.repetitions_spin.setRange(1, 99)
        self.repetitions_spin.setValue(DEFAULT_REPETITIONS)
        for spin, default in ((self.start_spin, DEFAULT_START_PERCENT), (self.step_spin, DEFAULT_STEP_PERCENT),
                              (self.repetitions_spin, DEFAULT_REPETITIONS)):
            enable_reset_on_right_click(spin, lambda spin=spin, default=default: spin.setValue(default),
                                        spin.textFromValue(default) + spin.suffix())
        self.toggle_button = make_button("", "", "ph.barbell", "primary")
        self.status_label = make_caption("", "")
        form = QFormLayout()
        form.setSpacing(theme.SPACE_2)
        form.addRow(make_label(lambda: self.tr("Starting speed")), self.start_spin)
        form.addRow(make_label(lambda: self.tr("Increase each time")), self.step_spin)
        form.addRow(make_label(lambda: self.tr("Repetitions per step")), self.repetitions_spin)
        layout = panel_layout(self)
        layout.addWidget(make_caption(
            lambda: self.tr("Speed goes up one step every N passes of the loop until it reaches 100 %.")
        ))
        layout.addLayout(form)
        layout.addWidget(self.toggle_button)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        self.toggle_button.clicked.connect(self.toggle)
        controller.practice_changed.connect(self.refresh)
        controller.loop_changed.connect(lambda _a, _b: self.refresh())
        self.refresh()
        on_language_change(self, self.refresh)

    def toggle(self) -> None:
        if self.controller.practice is not None:
            self.controller.stop_practice()
            return
        session = PracticeSession(self.start_spin.value(), self.step_spin.value(), self.repetitions_spin.value())
        if not self.controller.start_practice(session):
            self.status_label.setText(self.tr("First set an A-B loop (L key, twice) or pick a saved one."))

    def refresh(self) -> None:
        practice = self.controller.practice
        self.toggle_button.setText(self.tr("Stop practice  (P)") if practice else self.tr("Start practice  (P)"))
        if practice is None:
            has_loop = self.controller.has_loop()
            self.status_label.setText(
                self.tr("Ready to start.") if has_loop else self.tr("Set an A-B loop (L key) and start.")
            )
        elif practice.is_finished:
            self.status_label.setText(self.tr("Practice finished: you completed every repetition at 100 %."))
        else:
            self.status_label.setText(self.tr("Speed {speed} %  ·  repetition {current} of {total}").format(
                speed=practice.speed_percent, current=practice.repetition + 1, total=practice.repetitions,
            ))


class AudioPanel(QWidget):
    """Balance entre el original y el MIDI en "Both"; qué se escucha se elige en el transporte."""

    balance_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.balance_slider = QSlider(Qt.Orientation.Horizontal)
        self.balance_slider.setRange(0, 100)
        self.balance_slider.setValue(round(DEFAULT_MIX_BALANCE * 100))
        enable_reset_on_right_click(self.balance_slider, lambda: self.balance_slider.setValue(round(DEFAULT_MIX_BALANCE * 100)))
        self._status: Text = lambda: self.tr("Choose MIDI or Both in the bar below to hear the selected source.")
        self.status_label = make_caption("")
        bind_call(self, self._apply_status)
        balance_labels = QHBoxLayout()
        balance_labels.addWidget(make_caption(lambda: self.tr("Original"), "Caption"))
        balance_labels.addStretch(1)
        balance_labels.addWidget(make_caption(lambda: self.tr("MIDI"), "Caption"))
        layout = panel_layout(self)
        layout.addWidget(make_caption(lambda: self.tr("BALANCE IN BOTH"), "SectionTitle"))
        layout.addWidget(self.balance_slider)
        layout.addLayout(balance_labels)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        self.balance_slider.valueChanged.connect(lambda value: self.balance_changed.emit(value / 100))

    def set_status(self, text: Text) -> None:
        """El estado del audio; una función lo rearma en el idioma vigente cuando este cambia."""
        self._status = text
        self._apply_status()

    def _apply_status(self) -> None:
        self.status_label.setText(self._status() if callable(self._status) else self._status)


class WorkActionsPanel(QWidget):
    run_step_requested = Signal(str)
    run_pipeline_requested = Signal(bool)
    includes_video_changed = Signal(bool)
    open_score_requested = Signal()
    import_pdf_requested = Signal()
    convert_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.video_notes_check = QCheckBox()
        bind_text(self.video_notes_check, lambda: self.tr("Video with falling notes"))
        bind_tooltip(self.video_notes_check, lambda: self.tr("Adds video transcription and fuse to the full pipeline"))
        self.pipeline_button = make_button(lambda: self.tr("Run full pipeline"), "", "ph.play", "primary")
        self.step_buttons: dict[str, QPushButton] = {}
        layout = panel_layout(self)
        layout.addWidget(make_caption(lambda: self.tr("PIPELINE"), "SectionTitle"))
        layout.addWidget(self.video_notes_check)
        layout.addWidget(self.pipeline_button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("SINGLE STEPS"), "SectionTitle"))
        for step in SINGLE_STEPS:
            button = make_button(lambda step=step: stage_label(step), "", STEP_ICONS[step])
            self.step_buttons[step] = button
            button.clicked.connect(lambda _checked=False, name=step: self.run_step_requested.emit(name))
            layout.addWidget(button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("SCORE"), "SectionTitle"))
        self.score_button = make_button(lambda: self.tr("Open score (PDF or MusicXML)"),
                                        lambda: self.tr("Opens with the system's default application"), "ph.file-pdf")
        self.import_button = make_button(lambda: self.tr("Import PDF score (OMR)..."),
                                         lambda: self.tr("Converts a printed score PDF to MusicXML and MIDI"),
                                         "ph.sparkle")
        self.convert_button = make_button(lambda: self.tr("Convert to project..."), "", "ph.folder-open")
        layout.addWidget(self.score_button)
        layout.addWidget(self.import_button)
        layout.addWidget(self.convert_button)
        layout.addStretch(1)
        self.pipeline_button.clicked.connect(
            lambda: self.run_pipeline_requested.emit(self.video_notes_check.isChecked())
        )
        self.video_notes_check.toggled.connect(self.includes_video_changed)
        self.score_button.clicked.connect(self.open_score_requested)
        self.import_button.clicked.connect(self.import_pdf_requested)
        self.convert_button.clicked.connect(self.convert_requested)

    def set_includes_video(self, value: bool) -> None:
        """La opción guardada de la obra; no vuelve a emitir includes_video_changed."""
        self.video_notes_check.blockSignals(True)
        self.video_notes_check.setChecked(value)
        self.video_notes_check.blockSignals(False)

    def set_can_include_video(self, can_include: bool) -> None:
        """Solo un video tiene notas que caen: con un audio o un MIDI la opción queda apagada y deshabilitada."""
        self.video_notes_check.setEnabled(can_include)
        if not can_include:
            self.set_includes_video(False)

    def set_is_quick(self, is_quick: bool) -> None:
        self.convert_button.setVisible(is_quick)
