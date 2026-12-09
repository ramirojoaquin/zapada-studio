"""Las barras del escenario: la de selección de notas, la del visor de piano (RollToolbar), la de cada visor
(ViewerBar) y las opciones de la tablatura."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QSlider, QToolButton, QVBoxLayout, QWidget

from zapada.app.player.transport import shortcut_tip as tip
from zapada.app.ui import theme
from zapada.app.ui.compact_bar import CompactBar, OverflowMenu
from zapada.app.ui.controls import ChipButton, FittedComboBox, IconButton, PanelCloseButton, SegmentedControl
from zapada.app.ui.data_names import instrument_name, relabel_combo
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.song_viewer_options import COLLAPSES_LAST_PROPERTY, ZoomOptions
from zapada.app.work.view_state import (
    DEFAULT_FINGERING_VISIBLE,
    DEFAULT_LOOKAHEAD_SECONDS,
    DEFAULT_NOTES_VISIBLE,
    DEFAULT_ROLL_MODE,
    DEFAULT_SPECTROGRAM_OPACITY_PERCENT,
    DEFAULT_STATISTICS_VISIBLE,
    MAX_LOOKAHEAD_SECONDS,
    MIN_LOOKAHEAD_SECONDS,
)
from zapada.instruments.catalog import load_catalog as load_instrument_catalog


class SelectionBar(QFrame):
    """Resumen de las notas elegidas y los botones para cambiarles la mano; solo se ve mientras hay selección.
    Flota arriba y al centro del rollo (no en la barra de herramientas, donde obligaba a una ventana más ancha
    que una pantalla de 1280 px) y se recoloca sola cuando cambia el tamaño del rollo."""

    left_requested = Signal()
    right_requested = Signal()
    swap_requested = Signal()
    clear_requested = Signal()

    TOP_MARGIN = 26

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("SelectionBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        parent.installEventFilter(self)
        self._count = 0
        self._left = 0
        self._right = 0
        self.summary_label = QLabel()
        self.summary_label.setObjectName("Caption")
        bind_call(self, self._apply_summary)
        self.left_button = ChipButton(lambda: self.tr("Left"), "ph.arrow-fat-left", lambda: tip("hand_left"))
        self.right_button = ChipButton(lambda: self.tr("Right"), "ph.arrow-fat-right", lambda: tip("hand_right"))
        self.swap_button = ChipButton(lambda: self.tr("Swap"), "ph.arrows-left-right", lambda: tip("hand_swap"))
        self.clear_button = IconButton("ph.x", lambda: tip("clear_selection"), size=26)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_1, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.summary_label, self.left_button, self.right_button, self.swap_button, self.clear_button):
            layout.addWidget(widget)
        self.left_button.clicked.connect(self.left_requested)
        self.right_button.clicked.connect(self.right_requested)
        self.swap_button.clicked.connect(self.swap_requested)
        self.clear_button.clicked.connect(self.clear_requested)
        self.hide()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._place()
        return super().eventFilter(watched, event)

    def _place(self) -> None:
        parent = self.parentWidget()
        size = self.sizeHint()
        width = min(size.width(), max(0, parent.width() - 2 * theme.SPACE_2))
        self.setGeometry((parent.width() - width) // 2, self.TOP_MARGIN, width, size.height())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._place()
        self.raise_()

    def _apply_summary(self) -> None:
        self.summary_label.setText(self.tr("{count} selected ({left} left, {right} right)").format(
            count=self._count, left=self._left, right=self._right))

    def set_selection(self, count: int, left: int, right: int) -> None:
        self._count, self._left, self._right = count, left, right
        self._apply_summary()
        self.setVisible(count > 0)
        if count > 0:
            self._place()

# Niveles de la barra de notas del piano: 0 entera; 1 sin los rótulos (Notas, Anticipación); 2 Comparar, Notas y
# Espectrograma solo con su ícono; 3 también Partitura y Desplazar o Cayendo.
ROLL_TOOLBAR_LEVELS = 4


class RollToolbar(CompactBar):
    """La barra de las notas del piano: fuente, comparar, notas, espectrograma, partitura, anticipación, Desplazar o
    Cayendo, zoom y el menú. Si no entra en su ancho se compacta por niveles, como el transporte."""

    lookahead_requested = Signal(float)
    statistics_toggled = Signal(bool)
    close_requested = Signal()
    score_view_requested = Signal()
    score_export_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.default_lookahead = DEFAULT_LOOKAHEAD_SECONDS
        self.setObjectName("RollToolbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.source_combo = FittedComboBox()
        bind_tooltip(self.source_combo, lambda: tip("cycle_source"))
        self.compare_check = ChipButton(lambda: self.tr("Compare"), "ph.git-diff", lambda: tip("toggle_compare"), True)
        self.compare_combo = FittedComboBox()
        self.compare_combo.setEnabled(False)
        self.notes_check = ChipButton(lambda: self.tr("Notes"), "ph.music-notes", lambda: tip("toggle_notes"), True)
        self.notes_check.setChecked(DEFAULT_NOTES_VISIBLE)
        self.is_fingering_blocked = False
        self.fingering_check = ChipButton(lambda: self.tr("Fingers"), "ph.hand", self._fingering_tooltip, True)
        self.fingering_check.setChecked(DEFAULT_FINGERING_VISIBLE)
        self.spectrogram_check = ChipButton(lambda: self.tr("Spectrogram"), "ph.waves", lambda: tip("toggle_spectrogram"), True)
        self.spectrogram_slider = QSlider(Qt.Orientation.Horizontal)
        self.spectrogram_slider.setRange(10, 100)
        self.spectrogram_slider.setValue(DEFAULT_SPECTROGRAM_OPACITY_PERCENT)
        self.spectrogram_slider.setFixedWidth(80)
        bind_tooltip(self.spectrogram_slider, lambda: self.tr("Spectrogram opacity"))
        self.spectrogram_slider.hide()
        self.view_mode = SegmentedControl()
        self.view_mode.add_option("scroll", lambda: self.tr("Scroll"), lambda: tip("toggle_roll_view"), "painted.roll")
        self.view_mode.add_option("falling", lambda: self.tr("Falling"), lambda: tip("toggle_roll_view"),
                                  "painted.falling")
        self.lookahead_caption = QLabel()
        bind_text(self.lookahead_caption, lambda: self.tr("Lookahead"))
        self.lookahead_caption.setObjectName("Caption")
        self.lookahead_slider = QSlider(Qt.Orientation.Horizontal)
        self.lookahead_slider.setRange(int(MIN_LOOKAHEAD_SECONDS * 2), int(MAX_LOOKAHEAD_SECONDS * 2))
        self.lookahead_slider.setFixedWidth(110)
        bind_tooltip(self.lookahead_slider, lambda: self.tr("Seconds of upcoming notes  (Ctrl+wheel on the notes)"))
        self.lookahead_label = QLabel(f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s")
        self.lookahead_label.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL))
        self.lookahead_label.setMinimumWidth(40)
        self.score_button = ChipButton(lambda: self.tr("Score"), "ph.file-pdf",
                                       lambda: self.tr("View or export the score of this work"))
        self.score_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.score_menu = QMenu(self.score_button)
        self.view_score_action = self.score_menu.addAction("")
        bind_text(self.view_score_action, lambda: self.tr("View score"))
        self.view_score_action.triggered.connect(self.score_view_requested)
        self.score_menu.addSeparator()
        self.export_actions: dict[str, QAction] = {}
        for extension, name in (("pdf", "PDF"), ("musicxml", "MusicXML"), ("mid", "MIDI")):
            action = self.score_menu.addAction("")
            bind_text(action, lambda name=name: self.tr("Export {format}...").format(format=name))
            action.triggered.connect(lambda _checked=False, value=extension: self.score_export_requested.emit(value))
            self.export_actions[extension] = action
        self.score_button.setMenu(self.score_menu)
        self.zoom_out_button = IconButton("ph.magnifying-glass-minus", lambda: tip("zoom_out"), size=30)
        self.zoom_in_button = IconButton("ph.magnifying-glass-plus", lambda: tip("zoom_in"), size=30)
        self.menu = QMenu(self)
        self.statistics_action = self.menu.addAction("")
        bind_text(self.statistics_action, lambda: self.tr("Statistics bar"))
        bind_tooltip(self.statistics_action, lambda: self.tr("Notes, hands, range and duration under the notes"))
        self.statistics_action.setCheckable(True)
        self.statistics_action.setChecked(DEFAULT_STATISTICS_VISIBLE)
        self.statistics_action.toggled.connect(self.statistics_toggled)
        self.menu_button = IconButton("ph.dots-three-vertical", lambda: self.tr("Notes options"), size=30)
        self.menu_button.clicked.connect(
            lambda: self.menu.exec(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height()))))
        self.close_button = PanelCloseButton(lambda: self.tr("Hide the notes"), "toggle_roll")
        self.close_button.clicked.connect(self.close_requested)
        for widget in (self.source_combo, self.compare_combo, self.spectrogram_slider, self.lookahead_slider):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.source_caption = QLabel()
        bind_text(self.source_caption, lambda: self.tr("Notes"))
        self.source_caption.setObjectName("Caption")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_3, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.source_caption, self.source_combo, self.compare_check, self.compare_combo,
                       self.notes_check, self.fingering_check, self.spectrogram_check, self.spectrogram_slider):
            layout.addWidget(widget)
        layout.addStretch(1)
        layout.addWidget(self.score_button)
        layout.addSpacing(theme.SPACE_2)
        for widget in (self.lookahead_caption, self.lookahead_slider, self.lookahead_label, self.view_mode,
                       self.zoom_out_button, self.zoom_in_button):
            layout.addWidget(widget)
        layout.addSpacing(theme.SPACE_1)
        layout.addWidget(self.menu_button)
        layout.addWidget(self.close_button)
        self.spectrogram_check.toggled.connect(self.spectrogram_slider.setVisible)
        self.lookahead_slider.valueChanged.connect(lambda value: self.lookahead_requested.emit(value / 2))
        enable_reset_on_right_click(
            self.notes_check, lambda: self.notes_check.setChecked(DEFAULT_NOTES_VISIBLE), self.tr("shown"))
        self._fingering_reset = enable_reset_on_right_click(
            self.fingering_check, lambda: self.fingering_check.setChecked(DEFAULT_FINGERING_VISIBLE), self.tr("hidden"))
        enable_reset_on_right_click(
            self.menu_button, lambda: self.statistics_action.setChecked(DEFAULT_STATISTICS_VISIBLE),
            lambda: self.tr("Statistics bar shown"))
        enable_reset_on_right_click(
            self.spectrogram_slider, lambda: self.spectrogram_slider.setValue(DEFAULT_SPECTROGRAM_OPACITY_PERCENT),
            f"{DEFAULT_SPECTROGRAM_OPACITY_PERCENT}%")
        enable_reset_on_right_click(
            self.lookahead_slider, lambda: self.lookahead_slider.setValue(round(self.default_lookahead * 2)))
        enable_reset_on_right_click(
            self.view_mode, lambda: self.view_mode.choose(DEFAULT_ROLL_MODE),
            lambda: self.view_mode.button(DEFAULT_ROLL_MODE).text())
        self.set_view_mode(DEFAULT_ROLL_MODE)

    def _fingering_tooltip(self) -> str:
        if self.is_fingering_blocked:
            return self.tr("The notes have no hand assigned, so there are no fingers to show. "
                           "Select notes and press 1 (left) or 2 (right).")
        return tip("toggle_fingering")

    def set_has_hands(self, has_hands: bool) -> None:
        """El chip Dedos se apaga con su motivo cuando ninguna nota tiene mano: sin mano no hay dedos que mostrar."""
        if self.is_fingering_blocked == (not has_hands):
            return
        self.is_fingering_blocked = not has_hands
        self.fingering_check.setEnabled(has_hands)
        self.fingering_check.setToolTip(self._fingering_tooltip())
        self._fingering_reset.refresh_hint()

    def compact_level_count(self) -> int:
        return ROLL_TOOLBAR_LEVELS

    def apply_compact_level(self, level: int) -> None:
        self.source_caption.setVisible(level < 1)
        self.lookahead_caption.setVisible(level < 1 and self.view_mode.current() == "falling")
        for chip in (self.compare_check, self.notes_check, self.fingering_check, self.spectrogram_check):
            chip.set_icon_only(level >= 2)
        self.score_button.set_icon_only(level >= 3)
        self.view_mode.set_icon_only(level >= 3)

    def set_view_mode(self, mode: str) -> None:
        self.view_mode.set_current(mode)
        is_falling = mode == "falling"
        self.lookahead_caption.setVisible(is_falling and self.compact_level < 1)
        for widget in (self.lookahead_slider, self.lookahead_label):
            widget.setVisible(is_falling)
        for widget in (self.zoom_in_button, self.zoom_out_button):
            widget.setVisible(mode == "scroll")
        self.spectrogram_slider.setVisible(self.spectrogram_check.isChecked())

    def set_default_lookahead(self, seconds: float) -> None:
        """Valor al que vuelve el deslizador con clic derecho: el de los ajustes."""
        self.default_lookahead = seconds

    def set_lookahead(self, seconds: float) -> None:
        self.lookahead_slider.blockSignals(True)
        self.lookahead_slider.setValue(round(seconds * 2))
        self.lookahead_slider.blockSignals(False)
        self.lookahead_label.setText(f"{seconds:.1f} s")

# Niveles de la barra de un visor antes de mandar opciones al menú Más: 0 entera; 1 el aviso pasa a su propia línea
# debajo de los controles; 2 sin "en" y con "Volver a mi parte" solo con su ícono; 3 el visor y los chips de las
# opciones solo con su ícono. Después, una opción más al menú por nivel (de la última a la primera) y, al final, la
# parte solo con su ícono.
VIEWER_BAR_TEXT_LEVELS = 4


class ViewerBar(CompactBar):
    """La barra de un visor del escenario (VIS-03): "Parte en Visor", el aviso del visor (octava corrida, sin notas),
    sus opciones, "Volver a mi parte", dividir y la X. Si no entra en su ancho se compacta por niveles, como el
    transporte, y las opciones que no entran pasan al menú Más: ningún texto se recorta y la barra nunca ensancha la
    ventana."""

    part_requested = Signal()
    viewer_requested = Signal()
    back_requested = Signal()
    split_requested = Signal()
    close_requested = Signal()
    all_parts_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ViewerBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        # Ruta de la parte abierta desde la multipista (MTK-05): "Todas las partes ›" antes del chip Parte, que sigue
        # abriendo el menú Parte.
        self.is_crumbs = False
        self.all_parts_button = ChipButton(lambda: self.tr("All parts"), "ph.stack",
                                           lambda: self.tr("Back to all the parts (Escape)"))
        self.all_parts_button.setObjectName("CrumbLink")
        self.all_parts_button.clicked.connect(self.all_parts_requested)
        self.crumb_separator = QLabel()
        self.crumb_separator.setObjectName("Caption")
        self.crumb_separator.setPixmap(icon("ph.caret-right").pixmap(QSize(12, 12)))
        for widget in (self.all_parts_button, self.crumb_separator):
            widget.hide()
        self.part_button = ChipButton("", "", lambda: tip("choose_part"))
        self.part_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.part_button.setIconSize(QSize(16, 16))
        self.part_button.clicked.connect(self.part_requested)
        self.in_label = QLabel()
        self.in_label.setObjectName("Caption")
        bind_text(self.in_label, lambda: self.tr("in"))
        self.viewer_button = ChipButton("", "", lambda: tip("choose_viewer"))
        self.viewer_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.viewer_button.setIconSize(QSize(16, 16))
        self.viewer_button.clicked.connect(self.viewer_requested)
        # El aviso se lee entero: en la fila si entra, si no en su propia línea debajo (con salto de línea).
        self.notice_label = QLabel()
        self.notice_label.setObjectName("ViewerNotice")
        self.notice_label.hide()
        self.options = QWidget()
        self.options_layout = QHBoxLayout(self.options)
        self.options_layout.setContentsMargins(0, 0, 0, 0)
        self.options_layout.setSpacing(theme.SPACE_2)
        self.overflow_menu = OverflowMenu(self)
        self.more_button = IconButton("ph.dots-three", lambda: self.tr("More options of this viewer"), size=30)
        self.more_button.clicked.connect(lambda: self.overflow_menu.show_below(self.more_button))
        self.more_button.hide()
        self.back_button = ChipButton(lambda: self.tr("Back to my part"), "ph.user-focus",
                                      lambda: tip("back_to_my_part"))
        self.back_button.clicked.connect(self.back_requested)
        self.back_button.hide()
        self.split_button = IconButton("ph.rows", lambda: tip("toggle_split"), is_checkable=True, size=30)
        self.split_button.clicked.connect(self.split_requested)
        self.close_button = IconButton("ph.x", size=PanelCloseButton.SIZE)
        bind_call(self, self._refresh_close_tooltip)
        self.close_button.setObjectName("PanelCloseButton")
        self.close_button.clicked.connect(self._on_close_clicked)
        row = self.controls_row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        for widget in (self.all_parts_button, self.crumb_separator, self.part_button, self.in_label,
                       self.viewer_button, self.notice_label):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.options)
        row.addWidget(self.more_button)
        row.addWidget(self.back_button)
        row.addWidget(self.split_button)
        row.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_3, theme.SPACE_1)
        layout.setSpacing(0)
        layout.addLayout(row)

    def compact_row(self) -> QHBoxLayout:
        return self.controls_row

    def add_options(self, options: QWidget) -> None:
        """Las opciones del visor: cada control de su fila puede pasar al menú Más si la barra no entra."""
        self.options_layout.addWidget(options)
        row = options.layout()
        for index in range(row.count()):
            control = row.itemAt(index).widget()
            if control is not None:
                self.overflow_menu.register(control, row)

    def compact_level_count(self) -> int:
        return VIEWER_BAR_TEXT_LEVELS + len(self.overflow_menu.slots) + 1

    def apply_compact_level(self, level: int) -> None:
        last = self.compact_level_count() - 1
        self._place_notice(is_below=level >= 1)
        self.in_label.setVisible(level < 2)
        self.back_button.set_icon_only(level >= 2)
        self.viewer_button.set_icon_only(level >= 3)
        self.part_button.set_icon_only(level >= last)
        self.all_parts_button.set_icon_only(level >= 3)
        in_menu = self.overflow_menu.overflow(max(0, level - VIEWER_BAR_TEXT_LEVELS + 1))
        self.more_button.setVisible(bool(in_menu))
        for slot in self.overflow_menu.slots:
            for control in (slot.control, *slot.control.findChildren(QWidget)):
                if isinstance(control, (ChipButton, SegmentedControl)):
                    collapse_level = 4 if control.property(COLLAPSES_LAST_PROPERTY) else 3
                    control.set_icon_only(level >= collapse_level and slot.control not in in_menu)

    def _place_notice(self, is_below: bool) -> None:
        """En la fila, el aviso va en una línea; debajo, ocupa todo el ancho de la barra y salta de línea."""
        if self.notice_label.wordWrap() == is_below:
            return
        is_hidden = self.notice_label.isHidden()
        if is_below:
            self.controls_row.removeWidget(self.notice_label)
            self.layout().addWidget(self.notice_label)
        else:
            self.layout().removeWidget(self.notice_label)
            self.controls_row.insertWidget(self.controls_row.indexOf(self.viewer_button) + 1, self.notice_label)
        self.notice_label.setWordWrap(is_below)
        self.notice_label.setVisible(not is_hidden)

    def set_part(self, label: str, part_icon) -> None:
        self.part_button.setText(label)
        self.part_button.setIcon(part_icon)

    def set_crumbs(self, is_crumbs: bool) -> None:
        """Con la ruta, la barra empieza con "Todas las partes ›" y la X vuelve a todas las partes."""
        if is_crumbs == self.is_crumbs:
            return
        self.is_crumbs = is_crumbs
        for widget in (self.all_parts_button, self.crumb_separator):
            widget.setVisible(is_crumbs)
        self._refresh_close_tooltip()
        self.refresh_soon()

    def _refresh_close_tooltip(self) -> None:
        self.close_button.setToolTip(self.tr("Close the part and go back to all of them (Escape)") if self.is_crumbs
                                     else self.tr("Close this viewer"))

    def _on_close_clicked(self) -> None:
        if self.is_crumbs:
            self.all_parts_requested.emit()
        else:
            self.close_requested.emit()

    def set_viewer(self, label: str, viewer_icon) -> None:
        self.viewer_button.setText(label)
        self.viewer_button.setIcon(viewer_icon)

    def set_notice(self, text: str) -> None:
        """El aviso vuelve a la fila o pasa debajo según entre: debajo, su largo no cambia el ancho de la fila."""
        self.notice_label.setText(text)
        self.notice_label.setVisible(bool(text))
        self.refresh_soon()

    def set_back_visible(self, is_visible: bool) -> None:
        self.back_button.setVisible(is_visible)

    def set_split(self, is_split: bool) -> None:
        self.split_button.setChecked(is_split)


class TablatureOptions(QWidget):
    """Opciones de la tablatura: el instrumento con el que se lee (las fichas de cuerdas con trastes) y el zoom."""

    instrument_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.instrument_combo = FittedComboBox()
        bind_tooltip(self.instrument_combo, lambda: self.tr("Instrument the part is read on"))
        for instrument in load_instrument_catalog().by_family("fretted"):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        relabel_combo(self, self.instrument_combo, instrument_name)
        self.instrument_combo.activated.connect(
            lambda index: self.instrument_chosen.emit(self.instrument_combo.itemData(index)))
        self.zoom = ZoomOptions()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.instrument_combo)
        layout.addWidget(self.zoom)

    def set_instrument(self, instrument_id: str) -> None:
        index = self.instrument_combo.findData(instrument_id)
        if index >= 0:
            self.instrument_combo.setCurrentIndex(index)
