"""Paneles de la barra lateral de la obra: marcadores, loops, práctica, audio y acciones de la obra."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from zapada.app.mixer.play_along import ToggleSwitch
from zapada.app.player.controller import DEFAULT_MIX_BALANCE, PlayerController
from zapada.app.player.practice import DEFAULT_REPETITIONS, DEFAULT_START_PERCENT, DEFAULT_STEP_PERCENT, PracticeSession
from zapada.app.player.transport import format_precise_time
from zapada.app.tasks.step_labels import REMAINING_STEPS_LABEL, stage_label, translate
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text, bind_tooltip, on_language_change
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.work.lyrics_language import LyricsLanguageSection
from zapada.app.work.lyrics_source import LyricsSourceSection
from zapada.app.work.markers_store import MarkersDocument
from zapada.works.pipeline import RemainingPlan

STEP_ICONS = {
    "transcribe-audio": "ph.music-notes", "analyze": "ph.waves",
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


def set_caption_text(label: QLabel, text: str) -> None:
    """Pone el texto de una etiqueta de estado y la oculta si queda vacía, para que no deje un hueco en el panel."""
    label.setText(text)
    label.setVisible(bool(text))


class SwitchRow(QWidget):
    """Fila con el rótulo a la izquierda y un `ToggleSwitch` a la derecha: el único estilo de interruptor de los paneles.
    Un clic en el rótulo también lo cambia."""

    toggled = Signal(bool)

    def __init__(self, text: Text, tooltip: Text = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.switch = ToggleSwitch()
        self.label = make_label(text)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.switch)
        bind_tooltip(self, tooltip)
        self.switch.toggled.connect(self.toggled)

    def isChecked(self) -> bool:
        return self.switch.isChecked()

    def setChecked(self, is_checked: bool) -> None:
        self.switch.setChecked(is_checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.switch.isEnabled():
            self.switch.click()
            return
        super().mousePressEvent(event)


def make_section_title(text: Text, button: IconButton | None = None) -> QWidget:
    """Título de sección; con un `button` de ícono a la derecha en la misma fila."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(make_caption(text, "SectionTitle"), 1)
    if button is not None:
        layout.addWidget(button)
    return row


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
            item.setIcon(icon("ph.flag", theme.ACCENT_TEXT))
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
        # Reproducir en su fila y Renombrar con Borrar debajo, como en Marcadores: 3 botones en una fila no entran en
        # el ancho de la barra lateral en castellano.
        layout.addWidget(play_button)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        for button in (rename_button, delete_button):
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


# Alto mínimo que la barra lateral le da a la práctica: el metrónomo, la práctica progresiva y el botón del modo de
# espera entran sin desplazarse con la ventana de 900 px; lo que sigue (teclado con luces, historial) se desplaza, así
# sumar secciones no agranda la ventana.
PRACTICE_VISIBLE_HEIGHT = 560
PROGRESSIVE_SLOT = 10


class PracticePanel(QWidget):
    """La barra lateral de práctica, ordenada por frecuencia de uso: cada sección declara su lugar con `PRACTICE_SLOT`
    (metrónomo 0, práctica progresiva 10, modo de espera 20, teclado con luces 30, historial 40)."""

    PRACTICE_SLOT = PROGRESSIVE_SLOT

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
        self.progressive = QWidget()
        progressive_layout = QVBoxLayout(self.progressive)
        progressive_layout.setContentsMargins(0, theme.SPACE_3, 0, 0)
        progressive_layout.setSpacing(theme.SPACE_2)
        progressive_layout.addWidget(make_caption(lambda: self.tr("PROGRESSIVE PRACTICE"), "SectionTitle"))
        progressive_layout.addWidget(make_caption(
            lambda: self.tr("Speed goes up one step every N passes of the loop until it reaches 100 %."), "Caption"
        ))
        progressive_layout.addLayout(form)
        progressive_layout.addWidget(self.toggle_button)
        progressive_layout.addWidget(self.status_label)
        content = QWidget()
        layout = panel_layout(content)
        layout.setSpacing(0)
        layout.addWidget(self.progressive)
        layout.addStretch(1)
        self._layout = layout
        self._slots: list[tuple[int, QWidget]] = [(PROGRESSIVE_SLOT, self.progressive)]
        self.scroll = QScrollArea()
        self.scroll.setObjectName("TaskScroll")
        content.setObjectName("TaskRows")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(content)
        self.scroll.setMinimumHeight(PRACTICE_VISIBLE_HEIGHT)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)
        self.toggle_button.clicked.connect(self.toggle)
        controller.practice_changed.connect(self.refresh)
        controller.loop_changed.connect(lambda _a, _b: self.refresh())
        self.refresh()
        on_language_change(self, self.refresh)

    def add_section(self, section: QWidget) -> None:
        """Agrega un bloque en el lugar que declara su `PRACTICE_SLOT` (sin él, al final)."""
        slot = getattr(section, "PRACTICE_SLOT", max(slot for slot, _widget in self._slots) + PROGRESSIVE_SLOT)
        position = sum(1 for existing, _widget in self._slots if existing <= slot)
        self._slots.insert(position, (slot, section))
        self._layout.insertWidget(position, section)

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
        self._status: Text = lambda: translate(
            "AudioPanel", "Choose MIDI or Both in the bar below to hear the selected source.")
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
    run_pipeline_requested = Signal()
    import_score_requested = Signal()
    tempo_requested = Signal()
    convert_requested = Signal()
    separate_requested = Signal()
    export_video_requested = Signal()
    export_audio_requested = Signal()
    clean_audio_requested = Signal()
    export_midi_requested = Signal()
    export_musicxml_requested = Signal()
    export_daw_requested = Signal()
    export_package_requested = Signal()
    analyze_chords_requested = Signal()
    find_sections_requested = Signal()
    chord_sheet_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._has_chords = False
        self.pipeline_button = make_button(lambda: translate("PipelineRunner", REMAINING_STEPS_LABEL), "", "ph.play", "primary")
        self._missing_plan = RemainingPlan()
        self._is_pipeline_running = False
        self.step_buttons: dict[str, QPushButton] = {}
        layout = panel_layout(self)
        layout.addWidget(make_caption(lambda: self.tr("STEPS"), "SectionTitle"))
        layout.addWidget(self.pipeline_button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("SINGLE STEPS"), "SectionTitle"))
        for step in SINGLE_STEPS:
            button = make_button(lambda step=step: stage_label(step), "", STEP_ICONS[step])
            self.step_buttons[step] = button
            button.clicked.connect(lambda _checked=False, name=step: self.run_step_requested.emit(name))
            layout.addWidget(button)
        self.separate_button = make_button(
            lambda: self.tr("Separate instruments"),
            lambda: self.tr("Separates the vocals, drums, bass, guitar and piano into their own tracks and "
                            "transcribes the piano alone, so the score does not mix in the other instruments"),
            "ph.faders")
        self.separate_button.hide()
        layout.addWidget(self.separate_button)
        self.lyrics_language = LyricsLanguageSection()
        self.lyrics_language.hide()
        layout.addWidget(self.lyrics_language)
        self.lyrics_source = LyricsSourceSection()
        self.lyrics_source.hide()
        layout.addWidget(self.lyrics_source)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("SCORE"), "SectionTitle"))
        self.import_button = make_button(lambda: self.tr("Import score..."),
                                         lambda: self.tr("Reads a printed or scanned score (PDF or image) with "
                                                         "optical recognition, or a digital score (MusicXML, "
                                                         "MuseScore, MEI, ABC, Humdrum), into MusicXML and MIDI"),
                                         "ph.sparkle")
        self.tempo_button = make_button(lambda: self.tr("Tempo..."),
                                        lambda: self.tr("Changes the playback tempo of this score (beats per minute) "
                                                        "and renders the notes and the audio again"),
                                        "ph.gauge")
        self.tempo_button.hide()
        self.convert_button = make_button(lambda: self.tr("Convert to project..."), "", "ph.folder-open")
        layout.addWidget(self.import_button)
        layout.addWidget(self.tempo_button)
        layout.addWidget(self.convert_button)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("HARMONY"), "SectionTitle"))
        self.analyze_chords_button = make_button(
            self._analyze_chords_text,
            lambda: self.tr("Detects the chords of the song in the audio, with no GPU. They show in the chords row of "
                            "the multitrack ruler and in the chord sheet"), "ph.music-notes")
        self.find_sections_button = make_button(
            lambda: self.tr("Find the sections"),
            lambda: self.tr("Finds the verses, choruses and other sections of the song and names them from the "
                            "chords and the lyrics"), "ph.flag")
        self.chord_sheet_button = make_button(
            lambda: self.tr("Chord sheet..."),
            lambda: self.tr("The chords and the lyrics on a page to read, print or export  (Ctrl+Shift+C)"),
            "ph.file-text")
        for widget in (self.analyze_chords_button, self.find_sections_button, self.chord_sheet_button):
            layout.addWidget(widget)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("EXPORT"), "SectionTitle"))
        self.export_video_button = make_button(
            lambda: self.tr("Video..."),
            lambda: self.tr("Makes an MP4 video with the viewers and the current mix, speed and transposition, "
                            "for example a karaoke without your instrument"), "ph.film-strip")
        self.export_audio_button = make_button(
            lambda: self.tr("Audio..."),
            lambda: self.tr("Saves the current mix and/or separated tracks as WAV, FLAC or MP3 files, with the "
                            "current speed and transposition"), "ph.speaker-high")
        self.export_midi_button = make_button(
            lambda: self.tr("MIDI..."),
            lambda: self.tr("One MIDI file with a track per part that has notes, plus the tempo and the markers"),
            "ph.music-notes")
        self.export_musicxml_button = make_button(
            lambda: self.tr("MusicXML..."), lambda: self.tr("The score of all the parts as MusicXML"), "ph.file-text")
        self.export_daw_button = make_button(
            lambda: self.tr("DAWproject..."),
            lambda: self.tr("A project for Bitwig, Studio One and other DAWs: the stems as audio, the MIDI of each "
                            "part, the tempo and the markers"), "ph.export")
        self.export_package_button = make_button(
            lambda: self.tr("Work package..."),
            lambda: self.tr("A .zapada file with the mixer, loops, markers, annotations, notes, lyrics, chords and "
                            "structure, to open this work in another Zapada Studio"), "ph.package")
        self.include_audio_check = SwitchRow(
            lambda: self.tr("Include the audio"),
            lambda: self.tr("Includes the audio and the stems in the package. Without them the package is small and "
                            "Zapada Studio downloads the audio again from its link when importing"))
        self.include_audio_check.setChecked(True)
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SPACE_2)
        grid.setVerticalSpacing(theme.SPACE_2)
        for index, button in enumerate((self.export_video_button, self.export_audio_button, self.export_midi_button,
                                        self.export_musicxml_button, self.export_daw_button,
                                        self.export_package_button)):
            grid.addWidget(button, index // 2, index % 2)
        self.export_grid = grid
        layout.addLayout(grid)
        layout.addWidget(self.include_audio_check)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("AUDIO"), "SectionTitle"))
        self.clean_audio_button = make_button(
            lambda: self.tr("Clean the audio..."),
            lambda: self.tr("Takes out the mains hum, the background noise and the clicks of the original audio, "
                            "without AI, in a separate file you can compare with the original"), "ph.eraser")
        layout.addWidget(self.clean_audio_button)
        layout.addStretch(1)
        self.analyze_chords_button.clicked.connect(self.analyze_chords_requested)
        self.find_sections_button.clicked.connect(self.find_sections_requested)
        self.chord_sheet_button.clicked.connect(self.chord_sheet_requested)
        self.export_video_button.clicked.connect(self.export_video_requested)
        self.export_audio_button.clicked.connect(self.export_audio_requested)
        self.clean_audio_button.clicked.connect(self.clean_audio_requested)
        self.export_midi_button.clicked.connect(self.export_midi_requested)
        self.export_musicxml_button.clicked.connect(self.export_musicxml_requested)
        self.export_daw_button.clicked.connect(self.export_daw_requested)
        self.export_package_button.clicked.connect(self.export_package_requested)
        self.pipeline_button.clicked.connect(self.run_pipeline_requested)
        self.import_button.clicked.connect(self.import_score_requested)
        self.tempo_button.clicked.connect(self.tempo_requested)
        self.convert_button.clicked.connect(self.convert_requested)
        self.separate_button.clicked.connect(self.separate_requested)
        on_language_change(self, self._refresh_pipeline_tooltip)

    def set_missing_steps(self, plan: RemainingPlan, is_running: bool) -> None:
        """"Completar lo que falta" se apaga cuando no hay nada por correr, con el motivo en el tooltip: todo hecho, lo
        que faltaba ya está en la cola (`is_running`) o lo que falta espera un paso que no puede correr. Con pasos por
        correr, el tooltip dice cuáles y en qué orden."""
        self._missing_plan, self._is_pipeline_running = plan, is_running
        self.pipeline_button.setEnabled(bool(plan.steps))
        self._refresh_pipeline_tooltip()

    def _refresh_pipeline_tooltip(self) -> None:
        plan = self._missing_plan
        if plan.steps:
            tooltip = translate("WorkActionsPanel", "Runs in order: {steps}").format(
                steps=", ".join(stage_label(step) for step in plan.steps))
        elif self._is_pipeline_running:
            tooltip = translate("WorkActionsPanel", "Nothing else to run: the missing steps are already in the Jobs "
                                                    "panel")
        elif plan.blocked:
            tooltip = translate("WorkActionsPanel", "Nothing can run now: {steps} wait for a step that cannot run "
                                                    "(see the Jobs panel)").format(
                steps=", ".join(stage_label(step) for step in plan.blocked))
        else:
            tooltip = translate("WorkActionsPanel", "Nothing is missing: every step of this work is done")
        self.pipeline_button.setToolTip(tooltip)

    def is_audio_included(self) -> bool:
        return self.include_audio_check.isChecked()

    def _analyze_chords_text(self) -> str:
        return self.tr("Read the chords again") if self._has_chords else self.tr("Read the chords from the audio")

    def set_has_chords(self, has_chords: bool) -> None:
        """Con los acordes ya leídos, el botón ofrece leerlos de nuevo."""
        self._has_chords = has_chords
        self.analyze_chords_button.setText(self._analyze_chords_text())

    def set_is_score(self, is_score: bool) -> None:
        self.tempo_button.setVisible(is_score)

    def set_can_separate(self, can_separate: bool) -> None:
        self.separate_button.setVisible(can_separate)

    def set_is_quick(self, is_quick: bool) -> None:
        self.convert_button.setVisible(is_quick)
