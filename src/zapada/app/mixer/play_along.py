"""Yo toco: el switch del encabezado con la parte elegida y el panel donde se elige.

El switch arranca apagado (TRK-08). El panel ofrece las pistas de la canción (teclas 1 a 6), las 9 familias del
catálogo con su conteo y un buscador; un instrumento sin pista propia suena dentro de otra y lo avisa (TRK-10).
Abajo, cómo suena la parte (Silenciada o Guía baja, con su nivel de 5 a 50 %) y "Abrir mis notas en su visor",
deshabilitado hasta que exista el motor de visores.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.icons import icon, solid_icon
from zapada.app.ui.live_text import bind_call
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.track_visuals import (
    FAMILIES,
    family_label,
    instrument_icon,
    node_color,
    node_icon,
    node_label,
    part_label,
    track_icon,
    track_label,
)
from zapada.audio.mix_state import DEFAULT_GUIDE_PERCENT, MAX_GUIDE_PERCENT, MIN_GUIDE_PERCENT, MixState, PartMode
from zapada.audio.track_tree import (
    NUMBERED_PART_KEYS,
    CatalogInstrument,
    PartChoice,
    TrackNode,
    choose_instrument,
    family_counts,
    find_node,
    part_choice,
    search_instruments,
    selectable_parts,
)

POPOVER_WIDTH = 340
POPOVER_LIST_HEIGHT = 380
OPTION_ICON_SIZE = 16


class ToggleSwitch(QAbstractButton):
    """Interruptor redondeado: apagado gris, prendido en acento."""

    WIDTH = 34
    HEIGHT = 18

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.WIDTH, self.HEIGHT)

    def sizeHint(self) -> QSize:
        return QSize(self.WIDTH, self.HEIGHT)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        is_on = self.isChecked()
        painter.setPen(Qt.PenStyle.NoPen)
        if not self.isEnabled():
            painter.setBrush(theme.SURFACE_RAISED)
        else:
            painter.setBrush(theme.ACCENT if is_on else theme.SURFACE_PRESSED)
        painter.drawRoundedRect(bounds, bounds.height() / 2, bounds.height() / 2)
        knob = bounds.height() - 4
        left = bounds.right() - knob - 2 if is_on else bounds.left() + 2
        painter.setBrush(theme.ON_ACCENT if is_on else theme.TEXT)
        painter.drawEllipse(QRectF(left, bounds.top() + 2, knob, knob))
        painter.end()


class PlayAlongControl(QWidget):
    """En el encabezado: "Yo toco", el switch y un botón con la parte elegida y su modo que abre el panel."""

    enabled_toggled = Signal(bool)
    panel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.label = QLabel()
        self.label.setObjectName("PlayAlongLabel")
        self.switch = ToggleSwitch()
        self.part_button = QToolButton()
        self.part_button.setObjectName("PlayAlongButton")
        self.part_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.part_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.part_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.part_button.setIconSize(QSize(OPTION_ICON_SIZE, OPTION_ICON_SIZE))
        self.part_button.setFixedHeight(theme.ICON_BUTTON_SIZE - 4)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.label)
        layout.addWidget(self.switch)
        layout.addWidget(self.part_button)
        self._state = MixState()
        self._part_name: Callable[[], str] = str
        self.switch.toggled.connect(self.enabled_toggled)
        self.part_button.clicked.connect(self.panel_requested)
        bind_call(self, self._retranslate)
        enable_reset_on_right_click(self.switch, lambda: self.switch.setChecked(False) if self.switch.isChecked()
                                    else None, lambda: self.tr("off"))

    def apply(self, state: MixState, part_name: Callable[[], str], part_icon: QIcon | None = None) -> None:
        """El estado de Yo toco con el nombre de la parte (una función que lo arma en el idioma vigente, para que el
        botón lo rehaga al cambiar el idioma) y su ícono (el de una unidad curada; si no, el de la pista)."""
        self._state = state
        self._part_name = part_name
        self.switch.blockSignals(True)
        self.switch.setChecked(state.is_your_part_enabled)
        self.switch.blockSignals(False)
        self.switch.update()
        track = state.your_part.track
        self.part_button.setIcon(part_icon or (track_icon(track) if track else icon("ph.headphones")))
        self.part_button.setProperty("active", state.is_your_part_enabled)
        self.part_button.style().polish(self.part_button)
        self._retranslate()

    def _retranslate(self) -> None:
        self.label.setText(self.tr("Play along"))
        state = self._state
        if state.your_part.track is None:
            text = self.tr("Choose my part")
        elif state.your_part.mode == PartMode.GUIDE:
            text = self.tr("{part}: guide {percent} %").format(part=self._part_name(),
                                                                 percent=state.your_part.guide_percent)
        else:
            text = self.tr("{part}: muted").format(part=self._part_name())
        self.part_button.setText(text)
        self.part_button.setToolTip(self.tr("Choose which part you play and how it sounds  (Y turns it on or off)"))
        self.switch.setToolTip(self.tr("Play along: your part goes quiet so you can play it  (Y)"))


def make_option(text: str, option_icon, tooltip: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("PartOption")
    button.setCheckable(True)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setIcon(option_icon)
    button.setIconSize(QSize(OPTION_ICON_SIZE, OPTION_ICON_SIZE))
    button.setToolTip(tooltip)
    return button


def make_group_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("PartGroup")
    return label


class PlayAlongPopover(QFrame):
    """Panel flotante de Yo toco. Elegir una opción emite `part_chosen`; el estado vuelve por `apply`."""

    part_chosen = Signal(object)
    enabled_toggle_requested = Signal()
    mode_chosen = Signal(object)
    guide_level_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(POPOVER_WIDTH)
        self.tree: tuple[TrackNode, ...] = ()
        self.catalog: tuple[CatalogInstrument, ...] = ()
        self.state = MixState()
        self.open_families: set[str] = set()
        self.options: dict[str, QPushButton] = {}
        self.title = QLabel()
        self.title.setObjectName("Title")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("Caption")
        self.subtitle.setWordWrap(True)
        self.search = QLineEdit()
        self.search.setObjectName("PartSearch")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("ph.magnifying-glass"), QLineEdit.ActionPosition.LeadingPosition)
        self.list_widget = QWidget()
        self.list_layout = QVBoxLayout(self.list_widget)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(POPOVER_LIST_HEIGHT)
        self.scroll.setWidget(self.list_widget)
        self.notice = QLabel()
        self.notice.setObjectName("PartNotice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        self.mode_label = QLabel()
        self.mode_label.setObjectName("SectionTitle")
        self.mode = SegmentedControl()
        self.mode.add_option(PartMode.MUTED, lambda: self.tr("Muted"),
                             lambda: self.tr("Your part does not sound"))
        self.guide_option = self.mode.add_option(PartMode.GUIDE, "",
                                                 lambda: self.tr("The original part sounds low under you, as a guide"))
        self.mode.selected.connect(lambda key: self.mode_chosen.emit(PartMode(key)))
        enable_reset_on_right_click(self.mode, lambda: self.mode.choose(PartMode.MUTED), lambda: self.tr("Muted"))
        self.guide_slider = QSlider(Qt.Orientation.Horizontal)
        self.guide_slider.setRange(MIN_GUIDE_PERCENT, MAX_GUIDE_PERCENT)
        self.guide_slider.setValue(DEFAULT_GUIDE_PERCENT)
        self.guide_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.guide_value = QLabel()
        self.guide_value.setObjectName("Caption")
        self.guide_value.setFixedWidth(36)
        self.guide_slider.valueChanged.connect(self._on_guide_changed)
        self.guide_label = QLabel()
        self.guide_label.setObjectName("Caption")
        self.open_viewer_check = QCheckBox()
        self.open_viewer_check.setEnabled(False)
        guide_row = QHBoxLayout()
        guide_row.addWidget(self.guide_label)
        guide_row.addWidget(self.guide_slider, 1)
        guide_row.addWidget(self.guide_value)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addWidget(self.search)
        layout.addWidget(self.scroll)
        layout.addWidget(self.notice)
        layout.addWidget(self.mode_label)
        layout.addWidget(self.mode)
        layout.addLayout(guide_row)
        layout.addWidget(self.open_viewer_check)
        self.search.textChanged.connect(lambda _text: self._rebuild_list())
        bind_call(self, self._retranslate)
        enable_reset_on_right_click(self.guide_slider, lambda: self.guide_slider.setValue(DEFAULT_GUIDE_PERCENT),
                                    f"{DEFAULT_GUIDE_PERCENT} %")

    # Contenido

    def set_contents(self, tree: tuple[TrackNode, ...], catalog: tuple[CatalogInstrument, ...]) -> None:
        self.tree = tree
        self.catalog = catalog
        self.open_families.clear()
        self.search.clear()
        self.notice.hide()
        self._rebuild_list()

    def apply(self, state: MixState) -> None:
        self.state = state
        self.mode.set_current(state.your_part.mode)
        self.guide_slider.blockSignals(True)
        self.guide_slider.setValue(state.your_part.guide_percent)
        self.guide_slider.blockSignals(False)
        self._refresh_guide_texts()
        self._refresh_checked()

    def show_notice(self, choice: PartChoice) -> None:
        """TRK-10: el instrumento elegido no tiene pista propia y suena dentro de otra."""
        if choice.sounds_inside is None or choice.instrument is None:
            self.notice.hide()
            return
        name = self._instrument_name(choice.instrument)
        self.notice.setText(self.tr("{instrument} has no track of its own: it sounds inside {track}. Play along "
                                    "mutes all of {track} (or leaves it as a low guide).").format(
            instrument=name, track=track_label(choice.sounds_inside)))
        self.notice.show()

    def popup_below(self, anchor: QWidget) -> None:
        self.notice.hide()
        self.fit_height()
        position = anchor.mapToGlobal(QPoint(anchor.width() - self.width(), anchor.height() + theme.SPACE_1))
        self.move(position)
        self.show()
        self.setFocus()

    def fit_height(self) -> None:
        """El alto que pide el contenido con el ancho fijo del panel. Una ventana solo respeta el mínimo de su layout,
        que no cuenta los textos que saltan de línea: con el subtítulo en 2 líneas (en castellano, o al cambiar de
        idioma) el layout apretaba la lista y "Cualquier instrumento (75)" asomaba debajo de "MI PARTE SUENA"."""
        layout = self.layout()
        layout.activate()
        height = layout.heightForWidth(self.width()) if layout.hasHeightForWidth() else self.sizeHint().height()
        if height != self.height():
            self.resize(self.width(), max(height, self.minimumHeight()))

    def event(self, event) -> bool:
        """Si el contenido cambia de alto con el panel abierto (un aviso, otro idioma), el panel se reacomoda."""
        is_handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and self.isVisible():
            self.fit_height()
        return is_handled

    # Teclado: 1 a 6 eligen pista, Y prende o apaga, Esc cierra (con el buscador enfocado, las teclas son texto).

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if Qt.Key.Key_1 <= key < Qt.Key.Key_1 + NUMBERED_PART_KEYS \
                and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.choose_numbered(key - Qt.Key.Key_0)
            return
        if key == Qt.Key.Key_Y and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.enabled_toggle_requested.emit()
            return
        super().keyPressEvent(event)

    def choose_numbered(self, number: int) -> None:
        parts = selectable_parts(self.tree)
        if 1 <= number <= min(NUMBERED_PART_KEYS, len(parts)):
            self._choose(part_choice(find_node(self.tree, parts[number - 1])))

    def option(self, key: str) -> QPushButton:
        """El botón de una opción: "none", "track:<id>", "family:<id>" o "instrument:<id>"."""
        return self.options[key]

    def _choose(self, choice: PartChoice) -> None:
        self.show_notice(choice)
        self.part_chosen.emit(choice)

    def _rebuild_list(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.options = {}
        query = self.search.text().strip()
        if query:
            self._add_search_results(query)
        else:
            self._add_song_tracks()
            self._add_families()
        self.list_layout.addStretch(1)
        self._refresh_checked()

    def _add_option(self, key: str, text: str, option_icon, tooltip: str, choice: PartChoice | None) -> QPushButton:
        button = make_option(text, option_icon, tooltip)
        if choice is not None:
            button.clicked.connect(lambda _checked=False, value=choice: self._choose(value))
        self.list_layout.addWidget(button)
        self.options[key] = button
        return button

    def _add_song_tracks(self) -> None:
        self.list_layout.addWidget(make_group_label(self.tr("Tracks of this song")))
        self._add_option("none", self.tr("Nothing, I just listen"), solid_icon("ph.headphones", theme.TEXT_FAINT),
                         self.tr("Everything sounds"), PartChoice(None))
        for number, track in enumerate(selectable_parts(self.tree), start=1):
            node = find_node(self.tree, track)
            text = node_label(node)
            if number <= NUMBERED_PART_KEYS:
                text = f"{text}    {number}"
            button = self._add_option(f"track:{track}", text, node_icon(node), self._track_tooltip(track),
                                      part_choice(node))
            if node.unit is not None:
                button.setStyleSheet(f"padding-left: {theme.SPACE_3 * node.depth()}px;")

    def _add_families(self) -> None:
        if not self.catalog:
            return
        self.list_layout.addWidget(make_group_label(
            self.tr("Any instrument ({count})").format(count=len(self.catalog))))
        counts = family_counts(self.catalog, FAMILIES)
        for family in FAMILIES:
            is_open = family in self.open_families
            button = self._add_option(f"family:{family}", f"{family_label(family)}    {counts[family]}",
                                      instrument_icon(family, family, theme.FAMILY_COLORS[family]), "", None)
            button.setCheckable(False)
            button.clicked.connect(lambda _checked=False, name=family: self._toggle_family(name))
            if is_open:
                for instrument in (item for item in self.catalog if item.family == family):
                    self._add_instrument(instrument, is_indented=True)

    def _add_search_results(self, query: str) -> None:
        results = search_instruments(tuple(replace(item, name=instrument_name(item.id, item.name)) for item in self.catalog),
                                     query)
        nodes = [find_node(self.tree, track) for track in selectable_parts(self.tree)]
        for node in (node for node in nodes if query.casefold() in node_label(node).casefold()):
            self._add_option(f"track:{node.id}", node_label(node), node_icon(node), self._track_tooltip(node.id),
                             part_choice(node))
        self.list_layout.addWidget(make_group_label(self.tr("{count} instruments").format(count=len(results))))
        for instrument in results:
            self._add_instrument(instrument)

    def _add_instrument(self, instrument: CatalogInstrument, is_indented: bool = False) -> None:
        choice = choose_instrument(instrument, self.tree)
        if choice.track is None:
            where = self.tr("This song has no track where it sounds")
        elif choice.sounds_inside is not None:
            where = self.tr("Sounds inside {track}").format(track=track_label(choice.sounds_inside))
        else:
            where = self.tr("Its own track: {track}").format(track=part_label(self.tree, choice.track))
        node = find_node(self.tree, choice.track) if choice.track else None
        color = node_color(node) if node is not None else theme.TEXT_FAINT
        button = self._add_option(f"instrument:{instrument.id}", f"{instrument_name(instrument.id, instrument.name)}\n{where}",
                                  instrument_icon(instrument.id, instrument.family, color), where,
                                  choice if choice.track is not None else None)
        button.setEnabled(choice.track is not None)
        if is_indented:
            button.setStyleSheet(f"padding-left: {theme.SPACE_5}px;")

    def _toggle_family(self, family: str) -> None:
        self.open_families ^= {family}
        self._rebuild_list()

    def _track_tooltip(self, track: str) -> str:
        node = find_node(self.tree, track)
        if node is not None and node.has_notes:
            return self.tr("Notes ready")
        return self.tr("No notes yet")

    def _instrument_name(self, instrument_id: str) -> str:
        return next((instrument_name(item.id, item.name) for item in self.catalog if item.id == instrument_id), instrument_id)

    def _refresh_checked(self) -> None:
        part = self.state.your_part
        node = find_node(self.tree, part.track) if part.track is not None else None
        is_unit_suggestion = node is not None and node.unit is not None and part.instrument == node.unit.instrument
        if part.track is None:
            current = "none"
        elif part.instrument is not None and part.instrument != part.track and not is_unit_suggestion:
            current = f"instrument:{part.instrument}"
        else:
            current = f"track:{part.track}"
        for key, button in self.options.items():
            if button.isCheckable():
                button.setChecked(key == current)

    def _on_guide_changed(self, value: int) -> None:
        self._refresh_guide_texts()
        self.guide_level_changed.emit(value)

    def _refresh_guide_texts(self) -> None:
        percent = self.guide_slider.value()
        self.guide_value.setText(f"{percent} %")
        self.guide_option.setText(self.tr("Low guide {percent} %").format(percent=percent))

    def _retranslate(self) -> None:
        self.title.setText(self.tr("Play along"))
        self.subtitle.setText(self.tr("Your part goes quiet so you can play it. Keys 1 to 6 choose a track, "
                                      "Y turns it on or off."))
        self.search.setPlaceholderText(self.tr("Search instrument"))
        self.mode_label.setText(self.tr("MY PART SOUNDS"))
        self.guide_label.setText(self.tr("Guide level"))
        self.open_viewer_check.setText(self.tr("Open my notes in their viewer"))
        self.open_viewer_check.setToolTip(self.tr("Arrives with the viewer engine: for now the notes are shown in "
                                                  "the piano roll"))
        self._refresh_guide_texts()
        self._rebuild_list()
