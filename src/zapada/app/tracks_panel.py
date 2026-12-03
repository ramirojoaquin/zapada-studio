"""Panel Pistas de la barra lateral: el mezclador de la obra separada.

Arriba los atajos Todo, Sin mi parte y Solo mi parte, y qué suena (el original o la mezcla de pistas). Una fila por
pista con color, ícono, nombre, M, S, volumen con su vúmetro y el botón de notas; Batería y Voces se abren en sus
piezas. Abajo, Optimizar. El panel solo muestra y pide: quien lo usa (MixSection) habla con el reproductor.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QSlider, QToolButton, QVBoxLayout, QWidget,
)

from zapada.app import theme
from zapada.app.controls import ElidedLabel, IconButton, SegmentedControl
from zapada.app.icons import icon
from zapada.app.live_text import Text, bind_call, bind_text, translate
from zapada.app.panels import make_button, make_caption, panel_layout
from zapada.app.reset_default import enable_reset_on_right_click
from zapada.app.track_visuals import track_color, track_icon, track_label
from zapada.mix_state import MixPreset, MixState, PartMode, TrackSettings
from zapada.track_tree import TrackNode, active_preset, is_inherited_mute, track_settings

DEFAULT_VOLUME_PERCENT = TrackSettings().volume_percent
ROW_ICON_SIZE = 18
CHILD_DOT_SIZE = 8
MUTE_SOLO_SIZE = QSize(22, 22)
VOLUME_WIDTH = 56


class TrackMeter(QWidget):
    """Vúmetro fino bajo el volumen: el nivel de la pista (0 a 1) en su color."""

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.color = color
        self.level = 0.0
        self.setFixedHeight(theme.TRACK_METER_HEIGHT)

    def set_level(self, level: float) -> None:
        level = max(0.0, min(1.0, level))
        if abs(level - self.level) > 0.004:
            self.level = level
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.SURFACE_PRESSED)
        bounds = QRectF(self.rect())
        painter.drawRoundedRect(bounds, 1.5, 1.5)
        if self.level > 0:
            painter.setBrush(self.color)
            painter.drawRoundedRect(QRectF(0, 0, bounds.width() * self.level, bounds.height()), 1.5, 1.5)
        painter.end()


class TrackVolume(QWidget):
    """Volumen de la pista (0 a 100 %) con el vúmetro debajo; clic derecho vuelve a 100 %."""

    volume_changed = Signal(int)

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(DEFAULT_VOLUME_PERCENT)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.meter = TrackMeter(color)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.slider)
        layout.addWidget(self.meter)
        self.setFixedWidth(VOLUME_WIDTH)
        self.slider.valueChanged.connect(self._on_value_changed)
        bind_call(self, self._refresh_tooltip)
        enable_reset_on_right_click(self.slider, lambda: self.slider.setValue(DEFAULT_VOLUME_PERCENT),
                                    f"{DEFAULT_VOLUME_PERCENT} %")

    def set_volume(self, percent: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(percent)
        self.slider.blockSignals(False)
        self._refresh_tooltip()

    def _on_value_changed(self, value: int) -> None:
        self._refresh_tooltip()
        self.volume_changed.emit(value)

    def _refresh_tooltip(self) -> None:
        tooltip = self.tr("Volume: {percent} %").format(percent=self.slider.value())
        hint_lines = self.slider.toolTip().split("\n")[1:]
        self.slider.setToolTip("\n".join([tooltip, *hint_lines]))


def make_toggle_letter(letter: Text, object_name: str, tooltip: Text) -> QToolButton:
    button = QToolButton()
    button.setObjectName(object_name)
    button.setCheckable(True)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFixedSize(MUTE_SOLO_SIZE)
    bind_text(button, letter)
    bind_call(button, lambda: button.setToolTip(tooltip() if callable(tooltip) else tooltip))
    return button


class TrackRow(QFrame):
    """Fila de una pista. Emite lo que pide el usuario; `apply` la pone al día con el estado del mezclador."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, int)
    expand_toggled = Signal(str, bool)
    notes_requested = Signal(str)

    def __init__(self, node: TrackNode, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.node = node
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        color = track_color(node.id)
        self.expand_button: IconButton | None = None
        if node.children:
            self.expand_button = IconButton("ph.caret-right", lambda: self.tr("Show or hide its pieces"),
                                            is_checkable=True, size=20)
            self.expand_button.setObjectName("ExpandButton")
            self.expand_button.toggled.connect(self._on_expand_toggled)
        self.icon_label = QLabel()
        if node.parent is None:
            self.icon_label.setPixmap(track_icon(node.id).pixmap(QSize(ROW_ICON_SIZE, ROW_ICON_SIZE)))
            self.icon_label.setFixedSize(ROW_ICON_SIZE + 4, ROW_ICON_SIZE + 4)
        else:
            self.icon_label.setFixedSize(CHILD_DOT_SIZE, CHILD_DOT_SIZE)
            self.icon_label.setStyleSheet(f"background: {color.name()}; border-radius: {CHILD_DOT_SIZE // 2}px;")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Nombre y detalle se recortan con elipsis: M, S, volumen y notas entran siempre en el ancho de la barra.
        self.name_label = ElidedLabel()
        self.name_label.setObjectName("TrackName")
        self.mine_badge = QLabel()
        self.mine_badge.setObjectName("MineBadge")
        self.mine_badge.hide()
        self.detail_label = ElidedLabel()
        self.detail_label.setObjectName("TrackDetail")
        self.mute_button = make_toggle_letter(lambda: self.tr("M", "mute"), "MuteButton",
                                              lambda: self.tr("Mute this track"))
        self.solo_button = make_toggle_letter(lambda: self.tr("S", "solo"), "SoloButton",
                                              lambda: self.tr("Solo: hear only the soloed tracks"))
        self.volume = TrackVolume(color)
        self.notes_button = IconButton("ph.music-notes", self._notes_tooltip, size=24)
        self.notes_button.setEnabled(node.has_notes)
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(0)
        name_row = QHBoxLayout()
        name_row.setSpacing(theme.SPACE_1)
        name_row.addWidget(self.name_label, 1)
        name_row.addWidget(self.mine_badge)
        texts.addLayout(name_row)
        texts.addWidget(self.detail_label)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1 if node.parent is None else theme.SPACE_5, 3, theme.SPACE_1, 3)
        layout.setSpacing(theme.SPACE_1)
        if self.expand_button is not None:
            layout.addWidget(self.expand_button)
        elif node.parent is None:
            layout.addSpacing(20 + theme.SPACE_1)
        layout.addWidget(self.icon_label)
        layout.addSpacing(2)
        layout.addLayout(texts, 1)
        layout.addWidget(self.mute_button)
        layout.addWidget(self.solo_button)
        layout.addWidget(self.volume)
        layout.addWidget(self.notes_button)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.mute_button.toggled.connect(lambda checked: self.mute_toggled.emit(self.node.id, checked))
        self.solo_button.toggled.connect(lambda checked: self.solo_toggled.emit(self.node.id, checked))
        self.volume.volume_changed.connect(lambda value: self.volume_changed.emit(self.node.id, value))
        self.notes_button.clicked.connect(lambda: self.notes_requested.emit(self.node.id))
        enable_reset_on_right_click(self.mute_button, lambda: self.mute_button.setChecked(False),
                                    lambda: self.tr("off"))
        enable_reset_on_right_click(self.solo_button, lambda: self.solo_button.setChecked(False),
                                    lambda: self.tr("off"))
        self._detail: Text = ""
        bind_call(self, self._retranslate)

    def _notes_tooltip(self) -> str:
        if self.node.has_notes:
            return self.tr("Show the notes of this track")
        return self.tr("No notes yet: this track has not been transcribed")

    def _retranslate(self) -> None:
        self.name_label.setText(track_label(self.node.id))
        self.mine_badge.setText(self.tr("I play"))
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        """El detalle y, en el tooltip del nombre, el texto entero por si la elipsis lo recortó."""
        detail = self._detail() if callable(self._detail) else self._detail
        self.detail_label.setText(detail)
        self.detail_label.setVisible(bool(detail))
        self.name_label.setToolTip("\n".join(text for text in (self.name_label.text(), detail) if text))

    def apply(self, settings: TrackSettings, is_inherited_mute: bool, is_mine: bool, detail: Text) -> None:
        for button, value in ((self.mute_button, settings.is_muted or is_inherited_mute),
                              (self.solo_button, settings.is_soloed)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self.mute_button.setProperty("inherited", is_inherited_mute and not settings.is_muted)
        self.mute_button.setEnabled(not is_inherited_mute)
        self.mute_button.style().polish(self.mute_button)
        self.volume.set_volume(settings.volume_percent)
        self.volume.slider.setEnabled(not (settings.is_muted or is_inherited_mute))
        self.name_label.setProperty("dimmed", settings.is_muted or is_inherited_mute)
        self.name_label.style().polish(self.name_label)
        self.setProperty("mine", is_mine)
        self.style().polish(self)
        self.mine_badge.setVisible(is_mine)
        self._detail = detail
        self._refresh_detail()

    def set_expanded(self, is_expanded: bool) -> None:
        if self.expand_button is None:
            return
        self.expand_button.blockSignals(True)
        self.expand_button.setChecked(is_expanded)
        self.expand_button.blockSignals(False)
        self._refresh_caret()

    def is_expanded(self) -> bool:
        return self.expand_button is not None and self.expand_button.isChecked()

    def _on_expand_toggled(self, is_expanded: bool) -> None:
        self._refresh_caret()
        self.expand_toggled.emit(self.node.id, is_expanded)

    def _refresh_caret(self) -> None:
        name = "ph.caret-down" if self.is_expanded() else "ph.caret-right"
        self.expand_button.setIcon(icon(name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))


class TracksPanel(QWidget):
    """Lo que el usuario pide se emite; el estado vuelve por `apply_state`, que es la única fuente de verdad."""

    preset_requested = Signal(object)
    mute_requested = Signal(str, bool)
    solo_requested = Signal(str, bool)
    volume_requested = Signal(str, int)
    notes_requested = Signal(str)
    expanded_changed = Signal(tuple)
    optimize_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tree: tuple[TrackNode, ...] = ()
        self.rows: dict[str, TrackRow] = {}
        self._state = MixState()
        self.presets = SegmentedControl()
        self.presets.setProperty("size", "large")
        self.presets.add_option(MixPreset.ALL, lambda: self.tr("All"),
                                lambda: self.tr("Everything sounds: the original recording, with Play along off"))
        self.presets.add_option(MixPreset.WITHOUT_MY_PART, lambda: self.tr("Without my part"),
                                lambda: self.tr("Turns Play along on: your part goes quiet so you can play it"))
        self.presets.add_option(MixPreset.ONLY_MY_PART, lambda: self.tr("Only my part"),
                                lambda: self.tr("Only your part sounds, to learn it"))
        self.presets.selected.connect(lambda key: self.preset_requested.emit(MixPreset(key)))
        enable_reset_on_right_click(self.presets, lambda: self.presets.choose(MixPreset.ALL),
                                    lambda: self.tr("All"))
        self.source_label = make_caption("", "MixStatus")
        self.rows_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_widget)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        self.rows_layout.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.rows_widget)
        self.optimize_button = make_button(lambda: self.tr("Optimize"), self._optimize_tooltip, "ph.lightning")
        self.optimize_notice = make_caption("", "MixNotice")
        self.optimize_notice.hide()
        self.optimize_status = make_caption("", "MixStatus")
        self._optimize_state = "idle"
        layout = panel_layout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_3)
        layout.addWidget(self.presets)
        layout.addWidget(self.source_label)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.optimize_notice)
        layout.addWidget(self.optimize_button)
        layout.addWidget(self.optimize_status)
        self.optimize_button.clicked.connect(self._on_optimize_clicked)
        self._is_original_active = True
        bind_call(self, self._retranslate)

    # Árbol y estado

    def set_tree(self, tree: tuple[TrackNode, ...], expanded: tuple[str, ...] = ()) -> None:
        for row in self.rows.values():
            self.rows_layout.removeWidget(row)
            row.deleteLater()
        self.rows = {}
        self.tree = tree
        position = 0
        for node in tree:
            for track in (node, *node.children):
                row = TrackRow(track)
                row.mute_toggled.connect(self.mute_requested)
                row.solo_toggled.connect(self.solo_requested)
                row.volume_changed.connect(self.volume_requested)
                row.notes_requested.connect(self.notes_requested)
                row.expand_toggled.connect(self._on_expand_toggled)
                self.rows_layout.insertWidget(position, row)
                position += 1
                self.rows[track.id] = row
            self.rows[node.id].set_expanded(node.id in expanded)
        self._refresh_children_visibility()
        self.set_optimize_state("idle")
        self.apply_state(self._state)

    def expanded(self) -> tuple[str, ...]:
        return tuple(node.id for node in self.tree if self.rows[node.id].is_expanded())

    def apply_state(self, state: MixState) -> None:
        self._state = state
        mine = state.your_part.track
        for node in self.tree:
            for track in (node, *node.children):
                is_mine = track.id == mine
                self.rows[track.id].apply(track_settings(state, track.id), is_inherited_mute(state, track),
                                          is_mine, self._detail_for(track, state, is_mine))
        preset = active_preset(state)
        if preset is None:
            self.presets.clear_selection()
        else:
            self.presets.set_current(preset)

    def set_levels(self, levels: dict) -> None:
        """Niveles de 0 a 1 por pista (30 veces por segundo). Una madre muestra el mayor entre el suyo y el de sus
        hijas: cuando suenan las hijas, el archivo de la madre calla y su nivel llega en 0."""
        for node in self.tree:
            children_levels = [float(levels.get(child.id, 0.0)) for child in node.children]
            for track, level in zip(node.children, children_levels):
                self.rows[track.id].volume.meter.set_level(level)
            own = max([float(levels.get(node.id, 0.0)), *children_levels])
            self.rows[node.id].volume.meter.set_level(own)

    def set_original_active(self, is_active: bool) -> None:
        self._is_original_active = is_active
        self._retranslate()

    # Optimizar

    def set_optimize_state(self, state: str) -> None:
        """idle (mezcla en vivo), running (renderizando), ready (suena el archivo) o invalidated (cambió algo)."""
        self._optimize_state = state
        self.optimize_button.setEnabled(state != "running")
        self.optimize_notice.setVisible(state == "invalidated")
        self._retranslate()

    def optimize_state(self) -> str:
        return self._optimize_state

    def _on_optimize_clicked(self) -> None:
        self.set_optimize_state("running")
        self.optimize_requested.emit()

    # Textos

    def _optimize_tooltip(self) -> str:
        return self.tr("Renders the current mix, speed and pitch to a file and plays that file: use it if the "
                       "playback stutters")

    def _detail_for(self, node: TrackNode, state: MixState, is_mine: bool) -> Text:
        if is_mine and state.is_your_part_enabled:
            if state.your_part.mode == PartMode.GUIDE:
                return lambda: translate("TracksPanel", "Low guide, {percent} %").format(
                    percent=state.your_part.guide_percent)
            return lambda: translate("TracksPanel", "Muted: you play it")
        if node.id == "drums" and node.children:
            return lambda: translate("TracksPanel", "{count} pieces").format(count=len(node.children))
        if node.id == "vocals" and node.children:
            return lambda: translate("TracksPanel", "Lead and backing")
        if node.parent is not None:
            return ""
        if node.has_notes:
            return lambda: translate("TracksPanel", "Notes ready")
        return ""

    def _retranslate(self) -> None:
        self.source_label.setText(self.tr("Playing the original recording") if self._is_original_active
                                  else self.tr("Playing the mix of the tracks"))
        texts = {
            "idle": (self.tr("Optimize"), self.tr("Mixing live. If playback stutters, Optimize plays a rendered file.")),
            "running": (self.tr("Optimizing..."), self.tr("Rendering the mix to a file.")),
            "ready": (self.tr("Optimized"), self.tr("Playing the rendered file: the processor rests.")),
            "invalidated": (self.tr("Optimize again"), self.tr("Mixing live.")),
        }
        button_text, status = texts[self._optimize_state]
        self.optimize_button.setText(button_text)
        self.optimize_status.setText(status)
        self.optimize_notice.setText(self.tr("The mix, the speed or the pitch changed: the optimized file no "
                                             "longer matches and the tracks are mixed live again."))

    def _on_expand_toggled(self, _track: str, _is_expanded: bool) -> None:
        self._refresh_children_visibility()
        self.expanded_changed.emit(self.expanded())

    def _refresh_children_visibility(self) -> None:
        for node in self.tree:
            is_expanded = self.rows[node.id].is_expanded()
            for child in node.children:
                self.rows[child.id].setVisible(is_expanded)
