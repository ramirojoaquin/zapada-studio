"""Centro de la vista de obra: el escenario. Arriba el video; debajo hasta 2 visores (piano, pentagrama, rollo o
tablatura), cada uno con su barra (VIS-03). El visor de piano tiene el teclado y las notas, que se reordenan según la
vista de notas (scroll: teclado y notas; falling: notas que caen y teclado) y se muestran u ocultan por separado. En
pantalla completa el transporte y, según lo elegido, un teclado sobre las teclas del video o un teclado flotante
aparte van encima del video. Con el mouse sobre el video aparece un botón de pantalla completa en la esquina."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QSlider, QSplitter,
    QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from zapada.app import theme
from zapada.app.clock import PlaybackClock
from zapada.app.compact_bar import CompactBar, OverflowMenu
from zapada.app.data_names import instrument_name, relabel_combo
from zapada.app.controls import (
    ChipButton, FittedComboBox, IconButton, PanelCloseButton, RestorePartButton, SegmentedControl,
)
from zapada.app.icons import icon
from zapada.app.live_text import bind_call, bind_text, bind_tooltip
from zapada.app.falling_roll import FallingRollWidget
from zapada.app.fingering_viewers import FingeringViewers
from zapada.app.floating_keyboard import (
    FloatingKeyboard, PanelRect, default_rect, denormalize_rect,
)
from zapada.app.key_geometry import VideoRect, fit_video_rect
from zapada.app.keyboard import KeyboardWidget, OverlayKeyboard, VisualPalette
from zapada.app.note_choice_options import NoteChoiceOptions
from zapada.app.notes_modes import NotesModeOptions, NotesModes
from zapada.app.notes_statistics import NotesStatisticsBar
from zapada.app.piano_roll import PianoRollWidget
from zapada.app.player import MpvVideoWidget
from zapada.app.transport import shortcut_tip as tip
from zapada.app.reset_default import enable_reset_on_right_click
from zapada.app.score_view import ScoreView
from zapada.app.drum_viewer import DrumWidget
from zapada.app.song_viewer_options import DrumOptions, KaraokeOptions, StaffPitchOptions, VoiceOptions, ZoomOptions
from zapada.app.string_viewer_controls import StringViewers
from zapada.app.tablature import TablatureWidget
from zapada.app.voice_panel import VoicePanel
from zapada.app.karaoke import KaraokeWidget
from zapada.app.view_state import (
    DEFAULT_LOOKAHEAD_SECONDS, DEFAULT_NOTES_VISIBLE, DEFAULT_PARTS_VISIBLE, DEFAULT_ROLL_MODE,
    DEFAULT_SPECTROGRAM_OPACITY_PERCENT, DEFAULT_STAGE_SLOTS, DEFAULT_STATISTICS_VISIBLE, MAX_LOOKAHEAD_SECONDS,
    MIN_LOOKAHEAD_SECONDS, NOTES_VIEWERS, STAGE_SIZE_COUNT, VIEWERS, StageSlot,
)
from zapada.app.viewer_catalog import (
    DRUM_VIEWER, KARAOKE_VIEWER, PIANO_VIEWER, ROLL_VIEWER, STAFF_VIEWER, TABLATURE_VIEWER, VOICE_VIEWER,
)
from zapada.instruments.catalog import load_catalog as load_instrument_catalog

# Partes del escenario que se muestran u ocultan: el video y, dentro del visor de piano, el teclado y las notas.
STAGE_PARTS = ("video", "keyboard", "roll")
# Las partes del visor de piano, que se muestran u ocultan por separado.
PIANO_PARTS = ("keyboard", "roll")
PIANO_PART_ORDER = {"scroll": ("keyboard", "roll"), "falling": ("roll", "keyboard")}
# Alturas relativas [video, visores, primera y segunda parte del piano]: las mismas proporciones de antes de los
# visores (video arriba; teclado de 104 y notas de 300 debajo).
DEFAULT_SIZES = {"scroll": [270, 404, 104, 300], "falling": [260, 404, 300, 104]}
KEYBOARD_MODES = ("full", "manual")
SPLIT_REFERENCE_HEIGHT = 1000
OVERLAY_KEYBOARD_FALLBACK = 0.18
DEFAULT_FRAME_SIZE = (1920, 1080)
TRANSPORT_OVERLAY_MARGIN = 16
CORNER_BUTTON_MARGIN = 14
CORNER_BUTTON_SIZE = 36
CORNER_FADE_MS = 160


def visual_palette() -> VisualPalette:
    """Paleta de las visualizaciones a partir de los tokens del tema."""
    return VisualPalette(
        right_hand=theme.ACCENT, left_hand=theme.SKY, compare=theme.VIOLET, background=theme.BACKGROUND,
        text_muted=theme.TEXT_MUTED, white_key=theme.KEY_WHITE, white_key_shade=theme.KEY_WHITE_SHADE,
        black_key=theme.KEY_BLACK, key_label=theme.KEY_LABEL, pedal=theme.TEXT_FAINT,
    )


def overlay_keyboard_band(video: VideoRect) -> tuple[float, float]:
    """(arriba, alto) del teclado en pantalla completa en píxeles del widget: la franja inferior del video."""
    height = video.height * OVERLAY_KEYBOARD_FALLBACK
    return video.y + video.height - height, height


class VideoFrame(QWidget):
    """Contenedor del video con hijos superpuestos (transporte y teclado en pantalla completa)."""

    resized = Signal()
    mouse_moved = Signal()
    fullscreen_toggled = Signal()
    close_requested = Signal()

    def __init__(self, video: MpvVideoWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.video = video
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f"background: {theme.BACKGROUND.name()};")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(video)
        self.setMouseTracking(True)
        video.installEventFilter(self)
        self.overlay_transport: QWidget | None = None
        self.overlay_keyboard: OverlayKeyboard | None = None
        self.floating_keyboard: FloatingKeyboard | None = None
        self.floating_geometry: tuple[float, float, float, float] | None = None
        self.keyboard_band: tuple[float, float] | None = None
        # Los botones de la esquina forman un grupo que aparece y se va junto: cerrar el video y pantalla completa.
        self.corner_group = QWidget(self)
        self._is_fullscreen = False
        self.corner_button = IconButton(
            "ph.corners-out", lambda: tip("exit_fullscreen" if self._is_fullscreen else "toggle_fullscreen"),
            size=CORNER_BUTTON_SIZE, parent=self.corner_group)
        self.corner_button.setObjectName("VideoCornerButton")
        self.corner_button.clicked.connect(self.fullscreen_toggled)
        self.close_button = PanelCloseButton(lambda: self.tr("Hide the video"), "toggle_video", CORNER_BUTTON_SIZE,
                                             self.corner_group)
        self.close_button.setObjectName("VideoCornerButton")
        self.close_button.setIcon(icon("ph.x", theme.TEXT))
        self.close_button.clicked.connect(self.close_requested)
        group_layout = QHBoxLayout(self.corner_group)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(theme.SPACE_2)
        group_layout.addWidget(self.close_button)
        group_layout.addWidget(self.corner_button)
        self.corner_effect = QGraphicsOpacityEffect(self.corner_group)
        self.corner_effect.setOpacity(0.0)
        self.corner_group.setGraphicsEffect(self.corner_effect)
        self.corner_animation = QPropertyAnimation(self.corner_effect, b"opacity", self)
        self.corner_animation.setDuration(CORNER_FADE_MS)
        self.corner_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.corner_animation.finished.connect(self._on_corner_faded)
        self.corner_timer = QTimer(self)
        self.corner_timer.setSingleShot(True)
        self.corner_timer.setInterval(theme.OVERLAY_HIDE_DELAY_MS)
        self.corner_timer.timeout.connect(self.hide_corner_button)
        self.corner_group.hide()
        self.set_fullscreen_state(False)
        # Una obra sin video (audio o MIDI) tapa el video, que sigue visible para que mpv pueda cargar el audio.
        self.placeholder = QLabel(self)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.placeholder.setStyleSheet(f"background: {theme.BACKGROUND.name()}; color: {theme.TEXT_FAINT.name()};")
        bind_text(self.placeholder, lambda: self.tr("Audio only: this work has no video"))
        self.placeholder.hide()

    def set_has_video(self, has_video: bool) -> None:
        self.placeholder.setVisible(not has_video)
        self.place_overlays()

    def set_fullscreen_state(self, is_fullscreen: bool) -> None:
        """El botón de la esquina entra o sale de pantalla completa según el estado; cerrar el video no va ahí."""
        self._is_fullscreen = is_fullscreen
        self.close_button.setVisible(not is_fullscreen)
        self.corner_button.setIcon(icon("ph.corners-in" if is_fullscreen else "ph.corners-out", theme.TEXT))
        self.corner_button.setToolTip(tip("exit_fullscreen" if is_fullscreen else "toggle_fullscreen"))

    def eventFilter(self, watched, event) -> bool:
        if watched is self.video and event.type() == QEvent.Type.MouseMove:
            self._on_pointer_moved()
        elif watched is self.video and event.type() == QEvent.Type.Leave:
            self._on_pointer_left()
        return False

    def mouseMoveEvent(self, event) -> None:
        self._on_pointer_moved()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._on_pointer_left()
        super().leaveEvent(event)

    def _on_pointer_moved(self) -> None:
        self.mouse_moved.emit()
        self.show_corner_button()

    def _on_pointer_left(self) -> None:
        if not self.rect().contains(self.mapFromGlobal(self.cursor().pos())):
            self.hide_corner_button()

    def show_corner_button(self) -> None:
        """Aparece con el mouse encima y se va solo tras 2.5 s quieto."""
        self.corner_timer.start()
        if self.corner_group.isVisible() and self.corner_animation.endValue() == 1.0:
            return
        self.corner_group.show()
        self.corner_group.raise_()
        self._fade_corner(1.0)

    def hide_corner_button(self) -> None:
        self.corner_timer.stop()
        if self.corner_group.underMouse():
            self.corner_timer.start()
            return
        if self.corner_group.isVisible():
            self._fade_corner(0.0)

    def _fade_corner(self, target: float) -> None:
        self.corner_effect.setEnabled(True)
        self.corner_animation.stop()
        self.corner_animation.setStartValue(self.corner_effect.opacity())
        self.corner_animation.setEndValue(target)
        self.corner_animation.start()

    def _on_corner_faded(self) -> None:
        # Opaco ya no hace falta el efecto, que sobre el video OpenGL puede dejar de componerse.
        if self.corner_animation.endValue() == 0.0:
            self.corner_group.hide()
        else:
            self.corner_effect.setEnabled(False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.place_overlays()
        self.resized.emit()

    def place_overlays(self) -> None:
        self.placeholder.setGeometry(self.rect())
        if self.placeholder.isVisible():
            self.placeholder.raise_()
        if self.overlay_transport is not None:
            hint = self.overlay_transport.sizeHint().height()
            margin = TRANSPORT_OVERLAY_MARGIN
            self.overlay_transport.setGeometry(margin, self.height() - hint - margin, self.width() - 2 * margin, hint)
        if self.overlay_keyboard is not None and self.keyboard_band is not None:
            top, height = self.keyboard_band
            self.overlay_keyboard.setGeometry(0, int(top), self.width(), int(height))
        if self.floating_keyboard is not None:
            self.floating_keyboard.set_panel_rect(self.floating_rect())
            self.floating_keyboard.raise_()
        if self.overlay_transport is not None:
            self.overlay_transport.raise_()
        self.corner_group.adjustSize()
        self.corner_group.move(self.width() - self.corner_group.width() - CORNER_BUTTON_MARGIN, CORNER_BUTTON_MARGIN)
        self.corner_group.raise_()

    def free_floating_rect(self) -> PanelRect:
        """Lugar libre del teclado flotante: el guardado o, si no hay, el de omisión arriba del teclado del video."""
        if self.floating_geometry is not None:
            return denormalize_rect(self.floating_geometry, self.width(), self.height())
        keyboard_top = self.keyboard_band[0] if self.keyboard_band is not None else None
        return default_rect(self.width(), self.height(), keyboard_top)

    def floating_rect(self) -> PanelRect:
        return self.free_floating_rect()


class KeyboardStrip(QWidget):
    """Teclado horizontal con menú (clic derecho o botón) para el ancho y la alineación con el video."""

    mode_requested = Signal(str)
    align_toggled = Signal(bool)
    reset_requested = Signal()
    close_requested = Signal()

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.keyboard = KeyboardWidget(clock)
        self.keyboard.set_palette(visual_palette())
        self.keyboard.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.keyboard.customContextMenuRequested.connect(lambda point: self.show_menu(self.keyboard.mapToGlobal(point)))
        self.menu = QMenu(self)
        group = QActionGroup(self)
        labels = {"full": lambda: self.tr("Full width"),
                  "manual": lambda: self.tr("Manual alignment")}
        self.mode_actions: dict[str, QAction] = {}
        for mode in KEYBOARD_MODES:
            action = self.menu.addAction("")
            bind_text(action, labels[mode])
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, name=mode: self.mode_requested.emit(name))
            self.mode_actions[mode] = action
        self.menu.addSeparator()
        self.align_action = self.menu.addAction("")
        bind_text(self.align_action, lambda: self.tr("Align keyboard"))
        self.align_action.setCheckable(True)
        bind_tooltip(self.align_action, lambda: tip("align_keyboard"))
        self.align_action.toggled.connect(self.align_toggled)
        self.reset_action = self.menu.addAction("")
        bind_text(self.reset_action, lambda: self.tr("Reset alignment"))
        self.reset_action.triggered.connect(self.reset_requested)
        self.menu_button = IconButton("ph.dots-three-vertical", lambda: self.tr("Keyboard options"), size=26)
        self.menu_button.setParent(self)
        self.menu_button.clicked.connect(
            lambda: self.show_menu(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height())))
        )
        self.close_button = PanelCloseButton(lambda: self.tr("Hide the keyboard"), "toggle_keyboard", 26, self)
        self.close_button.clicked.connect(self.close_requested)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.keyboard)
        self.setMinimumHeight(48)
        self.set_mode("full")

    def set_closable(self, is_closable: bool) -> None:
        self.close_button.setVisible(is_closable)

    def show_menu(self, position: QPoint) -> None:
        self.menu.exec(position)

    def set_mode(self, mode: str) -> None:
        self.mode_actions[mode].setChecked(True)

    def set_aligning(self, is_aligning: bool) -> None:
        self.align_action.blockSignals(True)
        self.align_action.setChecked(is_aligning)
        self.align_action.blockSignals(False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.close_button.move(self.width() - self.close_button.width() - theme.SPACE_1, theme.SPACE_1)
        self.menu_button.move(self.close_button.x() - self.menu_button.width() - theme.SPACE_1, theme.SPACE_1)
        self.close_button.raise_()
        self.menu_button.raise_()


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
                       self.notes_check, self.spectrogram_check, self.spectrogram_slider):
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

    def compact_level_count(self) -> int:
        return ROLL_TOOLBAR_LEVELS

    def apply_compact_level(self, level: int) -> None:
        self.source_caption.setVisible(level < 1)
        self.lookahead_caption.setVisible(level < 1 and self.view_mode.current() == "falling")
        for chip in (self.compare_check, self.notes_check, self.spectrogram_check):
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
                    control.set_icon_only(level >= 3 and slot.control not in in_menu)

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


class ViewerPane(QFrame):
    """Un visor del escenario: su barra arriba y su cuerpo (el widget del visor) debajo."""

    def __init__(self, viewer: str, body: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.bar = ViewerBar()
        self.body = body
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addWidget(body, 1)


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


class Stage(QWidget):
    """El escenario (VIS-03, VIS-07): el video arriba y debajo hasta 2 visores, cada uno con su barra. Los visores
    son piano (teclado con el rollo o la cascada, VIS-09), pentagrama (VIS-18), rollo, tablatura (VIS-25), los de
    cuerdas y de digitación, batería (VIS-16), voz (VIS-17) y karaoke (LYR-06); cada uno tiene un solo panel, que
    se ordena y se muestra según los lugares (`slots`). Dentro del piano, el teclado y las
    notas se siguen mostrando u ocultando por separado (`visible_parts`). La lógica de qué parte ve cada lugar es de
    la vista de obra; el escenario solo la muestra y avisa lo que pide la persona."""

    parts_changed = Signal()
    floating_geometry_changed = Signal(object)
    close_requested = Signal(str)
    viewer_close_requested = Signal(str)
    part_menu_requested = Signal(str)
    viewer_menu_requested = Signal(str)
    back_to_my_part_requested = Signal(str)
    split_requested = Signal()
    split_moved = Signal()
    all_parts_requested = Signal()
    restore_requested = Signal(str)
    viewer_restore_requested = Signal()

    def __init__(self, video: MpvVideoWidget, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.video = video
        self.video_frame = VideoFrame(self.video)
        self.keyboard_strip = KeyboardStrip(clock)
        self.keyboard = self.keyboard_strip.keyboard
        self.roll_toolbar = RollToolbar()
        self.roll = PianoRollWidget(clock)
        self.falling = FallingRollWidget(clock)
        self.falling.set_palette(visual_palette())
        self.score_view = ScoreView(clock)
        self.generic_roll = PianoRollWidget(clock)
        self.tablature = TablatureWidget(clock)
        self.drums = DrumWidget(clock)
        self.voice_panel = VoicePanel(clock)
        self.voice = self.voice_panel.voice
        self.voice_karaoke = self.voice_panel.karaoke
        self.karaoke = KaraokeWidget(clock)
        self.roll_widgets = {"scroll": self.roll, "falling": self.falling}
        self.statistics_bar = NotesStatisticsBar()
        self.roll_stack = QStackedWidget()
        self.roll_stack.addWidget(self.roll)
        self.roll_stack.addWidget(self.falling)
        self.selection_bar = SelectionBar(self.roll_stack)
        self.roll_stack.currentChanged.connect(lambda _index: self.selection_bar.raise_())
        self.roll_part = QWidget()
        roll_layout = QVBoxLayout(self.roll_part)
        roll_layout.setContentsMargins(0, 0, 0, 0)
        roll_layout.setSpacing(0)
        roll_layout.addWidget(self.roll_toolbar)
        roll_layout.addWidget(self.roll_stack, 1)
        roll_layout.addWidget(self.statistics_bar)
        # Lo dibuja el propio video en su pasada; coordenadas de video_frame, donde el video ocupa todo.
        self.overlay_keyboard = OverlayKeyboard(clock, self.video)
        self.overlay_keyboard.set_palette(visual_palette())
        self.video.overlays.append(self.overlay_keyboard)
        self.floating_keyboard = FloatingKeyboard(clock, visual_palette(), self.video_frame)
        self.floating_keyboard.hide()
        self.floating_keyboard.reset_requested.connect(self.reset_floating_geometry)
        self.floating_keyboard.geometry_committed.connect(self._on_floating_committed)
        self.video_frame.close_requested.connect(lambda: self.close_requested.emit("video"))
        self.keyboard_strip.close_requested.connect(lambda: self.close_requested.emit("keyboard"))
        self.roll_toolbar.close_requested.connect(lambda: self.close_requested.emit("roll"))
        self.score_view.close_requested.connect(lambda: self.viewer_close_requested.emit(STAFF_VIEWER))
        self.piano_splitter = QSplitter(Qt.Orientation.Vertical)
        self.piano_splitter.setChildrenCollapsible(False)
        self.piano_splitter.setHandleWidth(6)
        self._piano_widgets = {"keyboard": self.keyboard_strip, "roll": self.roll_part}
        for name in PIANO_PART_ORDER["scroll"]:
            self.piano_splitter.addWidget(self._piano_widgets[name])
        # Las franjas para volver a mostrar el teclado o las notas van fuera del divisor (sus alturas guardadas no
        # cambian), en el borde donde estaba cada parte.
        self.restore_buttons = {
            "video": RestorePartButton(lambda: self.tr("Show the video"), "toggle_video"),
            "keyboard": RestorePartButton(lambda: self.tr("Show the keyboard"), "toggle_keyboard"),
            "roll": RestorePartButton(lambda: self.tr("Show the notes"), "toggle_roll"),
        }
        self.viewer_restore_button = RestorePartButton(lambda: self.tr("Show a viewer"), "choose_viewer")
        for part, button in self.restore_buttons.items():
            button.clicked.connect(lambda _checked=False, name=part: self.restore_requested.emit(name))
        self.viewer_restore_button.clicked.connect(self.viewer_restore_requested)
        self.piano_body = QWidget()
        self.piano_body_layout = QVBoxLayout(self.piano_body)
        self.piano_body_layout.setContentsMargins(0, 0, 0, 0)
        self.piano_body_layout.setSpacing(0)
        self.piano_body_layout.addWidget(self.piano_splitter, 1)
        self._place_piano_restore_buttons("scroll")
        self.roll_options = ZoomOptions()
        self.tablature_options = TablatureOptions()
        self.drum_options = DrumOptions()
        self.voice_options = VoiceOptions()
        self.karaoke_options = KaraokeOptions()
        self.staff_pitch_options = StaffPitchOptions()
        # Visores de familia, cada uno con sus opciones en la barra: los de cuerdas (F9a: guitarra, bajo, ukelele y
        # frotadas), los de digitación (F9b: llaves, pistones, vara, armónica y bandoneón) y los de F9c (batería, voz y
        # karaoke, y Escrita o Altura real en el pentagrama).
        self.strings = StringViewers(clock, self)
        self.fingering = FingeringViewers(clock, self)
        self.song_canvases = {DRUM_VIEWER: self.drums, VOICE_VIEWER: self.voice, KARAOKE_VIEWER: self.karaoke}
        song_option_widgets = {DRUM_VIEWER: self.drum_options, VOICE_VIEWER: self.voice_options,
                               KARAOKE_VIEWER: self.karaoke_options, STAFF_VIEWER: self.staff_pitch_options}
        bodies = {PIANO_VIEWER: self.piano_body, STAFF_VIEWER: self.score_view, ROLL_VIEWER: self.generic_roll,
                  TABLATURE_VIEWER: self.tablature, **self.strings.canvases, **self.fingering.canvases,
                  **self.song_canvases, VOICE_VIEWER: self.voice_panel}
        self.panes = {viewer: ViewerPane(viewer, bodies[viewer]) for viewer in VIEWERS}
        self.panes[ROLL_VIEWER].bar.add_options(self.roll_options)
        self.panes[TABLATURE_VIEWER].bar.add_options(self.tablature_options)
        for viewer, options in {**self.strings.option_widgets, **self.fingering.option_widgets,
                                **song_option_widgets}.items():
            self.panes[viewer].bar.add_options(options)
        # Notas: la representación propia o el pianoroll en Scroll o Falling, en los visores con alturas (VIS-28).
        notes_canvases = {viewer: bodies[viewer] for viewer in NOTES_VIEWERS}
        notes_canvases[VOICE_VIEWER] = self.voice
        self.notes_options = {viewer: NotesModeOptions(viewer) for viewer in NOTES_VIEWERS}
        for viewer, options in self.notes_options.items():
            self.panes[viewer].bar.add_options(options)
        self.notes_modes = NotesModes(self.notes_options, notes_canvases, self)
        # Sensibilidad y Motor de la parte (ronda 6), después de las opciones propias de cada visor; el karaoke no
        # muestra notas.
        self.note_choice_options = {viewer: NoteChoiceOptions() for viewer in VIEWERS if viewer != KARAOKE_VIEWER}
        for viewer, options in self.note_choice_options.items():
            self.panes[viewer].bar.add_options(options)
        for viewer, pane in self.panes.items():
            pane.bar.part_requested.connect(lambda name=viewer: self.part_menu_requested.emit(name))
            pane.bar.viewer_requested.connect(lambda name=viewer: self.viewer_menu_requested.emit(name))
            pane.bar.back_requested.connect(lambda name=viewer: self.back_to_my_part_requested.emit(name))
            pane.bar.split_requested.connect(self.split_requested)
            pane.bar.close_requested.connect(lambda name=viewer: self.viewer_close_requested.emit(name))
            pane.bar.all_parts_requested.connect(self.all_parts_requested)
        self.viewer_splitter = QSplitter(Qt.Orientation.Vertical)
        self.viewer_splitter.setChildrenCollapsible(False)
        self.viewer_splitter.setHandleWidth(6)
        for viewer in VIEWERS:
            self.viewer_splitter.addWidget(self.panes[viewer])
        self.viewer_splitter.splitterMoved.connect(lambda _position, _index: self.split_moved.emit())
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self.splitter.addWidget(self.video_frame)
        self.splitter.addWidget(self.viewer_splitter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.restore_buttons["video"])
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self.viewer_restore_button)
        self.is_video_collapsed = False
        self.is_awaiting_render_context = False
        self.roll_mode = DEFAULT_ROLL_MODE
        self.visible_parts = {part: DEFAULT_PARTS_VISIBLE[part] for part in STAGE_PARTS}
        self.slots: tuple[StageSlot, ...] = DEFAULT_STAGE_SLOTS
        self.is_fullscreen = False
        self.fullscreen_keyboard = "overlay"
        self.frame_size = DEFAULT_FRAME_SIZE
        self.video_frame.resized.connect(self.update_video_rect)
        self.splitter.splitterMoved.connect(lambda _position, _index: self.update_video_rect())
        self.piano_splitter.splitterMoved.connect(lambda _position, _index: self.update_video_rect())
        self.apply_sizes(DEFAULT_SIZES["scroll"])
        self._apply_visibility()


    def sizeHint(self) -> QSize:
        """El escenario pide solo su mínimo de alto: el resto lo toma por stretch, así la franja de la multipista
        (que pide el alto de todos sus carriles) no se achica cuando hay lugar."""
        hint = super().sizeHint()
        hint.setHeight(self.minimumSizeHint().height())
        return hint
    def visual_widgets(self) -> tuple:
        return (self.keyboard, self.falling, self.overlay_keyboard)

    def note_keyboards(self) -> tuple[KeyboardWidget, ...]:
        """Teclados que encienden notas y pedal (el flotante va completo o, si se pide, alineado con el video)."""
        return (self.keyboard, self.overlay_keyboard, self.floating_keyboard.keyboard)

    def set_floating_geometry(self, geometry: tuple[float, float, float, float] | None) -> None:
        self.video_frame.floating_geometry = geometry
        self.video_frame.place_overlays()

    def reset_floating_geometry(self) -> None:
        self.set_floating_geometry(None)
        self.floating_geometry_changed.emit(None)

    def _on_floating_committed(self, geometry: tuple) -> None:
        self.video_frame.floating_geometry = geometry
        self.floating_geometry_changed.emit(geometry)

    def set_frame_size(self, frame_size: tuple[int, int] | None) -> None:
        """Tamaño del cuadro del video, para saber dónde se ve dentro del widget; sin dato, el de omisión."""
        if frame_size and frame_size[0] > 0 and frame_size[1] > 0:
            self.frame_size = frame_size
        else:
            self.frame_size = DEFAULT_FRAME_SIZE
        self.update_video_rect()

    def set_keyboard_mode(self, mode: str) -> None:
        for widget in (self.keyboard, self.falling):
            widget.set_geometry_mode(mode)
        self.keyboard_strip.set_mode(mode)

    def set_manual_alignment(self, alignment) -> None:
        for widget in self.visual_widgets():
            widget.set_manual_alignment(alignment)

    def set_roll_mode(self, mode: str) -> None:
        """Reordena el teclado y las notas dentro del visor de piano y recupera los tamaños de ese modo."""
        if mode == self.roll_mode and self.roll_stack.currentWidget() is self.roll_widgets[mode]:
            return
        self.roll_mode = mode
        self.roll_stack.setCurrentWidget(self.roll_widgets[mode])
        self.roll_toolbar.set_view_mode(mode)
        for position, name in enumerate(PIANO_PART_ORDER[mode]):
            self.piano_splitter.insertWidget(position, self._piano_widgets[name])
        self._place_piano_restore_buttons(mode)
        self.update_video_rect()

    def _place_piano_restore_buttons(self, mode: str) -> None:
        """Cada franja de volver a mostrar queda en el borde donde está su parte: la primera del modo arriba, la
        segunda abajo."""
        first, second = PIANO_PART_ORDER[mode]
        self.piano_body_layout.removeWidget(self.restore_buttons[first])
        self.piano_body_layout.removeWidget(self.restore_buttons[second])
        self.piano_body_layout.insertWidget(0, self.restore_buttons[first])
        self.piano_body_layout.addWidget(self.restore_buttons[second])

    def ordered_parts(self) -> tuple[str, ...]:
        """El video y, dentro del visor de piano, el teclado y las notas en el orden del modo."""
        return ("video", *PIANO_PART_ORDER[self.roll_mode])

    # Visores: qué lugar muestra cada uno.

    def set_slots(self, slots: tuple[StageSlot, ...]) -> None:
        """Los visores del escenario de arriba abajo (0, 1 o 2)."""
        self.slots = tuple(slots)
        if PIANO_VIEWER in self.shown_viewers() and not any(self.visible_parts[part] for part in PIANO_PARTS):
            # El piano vuelve al escenario con el teclado y las notas (salió al ocultarse los 2).
            self.visible_parts.update({part: True for part in PIANO_PARTS})
        for position, slot in enumerate(self.slots):
            self.viewer_splitter.insertWidget(position, self.panes[slot.viewer])
        is_split = len(self.slots) > 1
        for pane in self.panes.values():
            pane.bar.set_split(is_split)
            pane.bar.close_button.setVisible(True)
        self._apply_visibility()
        self.parts_changed.emit()

    def shown_viewers(self) -> tuple[str, ...]:
        return tuple(slot.viewer for slot in self.slots)

    def is_viewer_shown(self, viewer: str) -> bool:
        """El visor está en el escenario y se ve (en pantalla completa solo el video, y el teclado si va abajo)."""
        if self.is_fullscreen:
            return viewer == PIANO_VIEWER and self.fullscreen_keyboard == "below"
        return viewer in self.shown_viewers()

    def split_sizes(self) -> tuple[int, int] | None:
        """Las alturas de los 2 visores cuando el escenario está dividido; None si no lo está."""
        if len(self.slots) < 2:
            return None
        sizes = dict(zip(VIEWERS, self._viewer_sizes(), strict=False))
        return sizes[self.slots[0].viewer], sizes[self.slots[1].viewer]

    def apply_split_sizes(self, split: tuple[int, int]) -> None:
        if len(self.slots) < 2:
            return
        # Antes de mostrarse el divisor no tiene alturas: se reparte una de referencia y Qt la escala al mostrarse.
        total = sum(self._viewer_sizes()) or SPLIT_REFERENCE_HEIGHT
        first = round(total * split[0] / max(1, sum(split)))
        sizes = {self.slots[0].viewer: first, self.slots[1].viewer: total - first}
        self.viewer_splitter.setSizes([sizes.get(self.viewer_splitter.widget(index).viewer, 0)
                                       for index in range(self.viewer_splitter.count())])

    def _viewer_sizes(self) -> list[int]:
        """Alturas de los paneles en el orden de VIEWERS (el divisor los tiene en el orden de los lugares)."""
        by_viewer = {self.viewer_splitter.widget(index).viewer: size
                     for index, size in enumerate(self.viewer_splitter.sizes())}
        return [by_viewer[viewer] for viewer in VIEWERS]

    # Alturas: video y visores, y dentro del piano el teclado y las notas.

    def sizes_to_save(self, saved: list[int]) -> list[int]:
        """[video, visores, primera y segunda parte del piano en el orden del modo]: las que se ven ahora y, para
        las ocultas, las guardadas (o las de omisión), así al volver a mostrarlas recuperan su altura."""
        sizes = list(saved) if len(saved) == STAGE_SIZE_COUNT else list(DEFAULT_SIZES[self.roll_mode])
        video_size, viewers_size = self.splitter.sizes()
        if self.is_part_shown("video") and video_size > 0:
            sizes[0] = video_size
        if self.slots and viewers_size > 0:
            sizes[1] = viewers_size
        for position, (name, size) in enumerate(zip(PIANO_PART_ORDER[self.roll_mode], self.piano_splitter.sizes(), strict=False)):
            if self.is_part_shown(name) and size > 0:
                sizes[2 + position] = size
        return sizes

    def apply_sizes(self, sizes: list[int]) -> None:
        sizes = sizes if len(sizes) == STAGE_SIZE_COUNT else DEFAULT_SIZES[self.roll_mode]
        self.splitter.setSizes(sizes[:2])
        self.piano_splitter.setSizes(sizes[2:])

    def set_part_visible(self, part: str, is_visible: bool) -> None:
        self.visible_parts[part] = is_visible
        self._apply_visibility()
        self.parts_changed.emit()

    def set_fullscreen(self, is_fullscreen: bool, keyboard_placement: str) -> None:
        self.is_fullscreen = is_fullscreen
        self.fullscreen_keyboard = keyboard_placement
        self._apply_visibility()

    def set_video_collapsed(self, is_collapsed: bool) -> None:
        """Una obra sin video con una parte abierta en la multipista no deja el cuadro negro del video arriba de su visor:
        el audio lo sigue llevando el reproductor aunque el cuadro no se vea (igual que con la multipista sola)."""
        if is_collapsed != self.is_video_collapsed:
            self.is_video_collapsed = is_collapsed
            self._apply_visibility()

    def set_awaiting_render_context(self, is_awaiting: bool) -> None:
        """El video solo crea su contexto de render al mostrarse y mpv no carga el medio (ni el audio) sin él: hasta
        entonces el cuadro se muestra aunque la vista lo oculte, y después vuelve a lo que la persona eligió."""
        if is_awaiting != self.is_awaiting_render_context:
            self.is_awaiting_render_context = is_awaiting
            self._apply_visibility()

    def _apply_visibility(self) -> None:
        overlay = self.is_fullscreen and self.fullscreen_keyboard == "overlay"
        floating = self.is_fullscreen and self.fullscreen_keyboard == "floating"
        if not self.is_fullscreen and not self.slots:
            self.visible_parts["video"] = True
        self.video_frame.setVisible(self.is_awaiting_render_context
                                    or (self.is_part_shown("video") and not self.is_video_collapsed))
        for viewer, pane in self.panes.items():
            pane.setVisible(self.is_viewer_shown(viewer))
            pane.bar.setVisible(not self.is_fullscreen)
        for name, widget in self._piano_widgets.items():
            widget.setVisible(self.is_part_shown(name))
        self.viewer_splitter.setVisible(any(self.is_viewer_shown(viewer) for viewer in VIEWERS))
        self._apply_restore_buttons_visibility()
        self.overlay_keyboard.setVisible(overlay)
        self.video_frame.overlay_keyboard = self.overlay_keyboard if overlay else None
        self.floating_keyboard.setVisible(floating)
        self.video_frame.floating_keyboard = self.floating_keyboard if floating else None
        self.video_frame.set_fullscreen_state(self.is_fullscreen)
        self.keyboard_strip.set_closable(not self.is_fullscreen)
        self.update_video_rect()

    def _apply_restore_buttons_visibility(self) -> None:
        """Las franjas de volver a mostrar: solo fuera de pantalla completa y solo de lo que se cerró (el video de una
        obra sin video no se ofrece; sin ningún visor, la franja abre el menú Visor)."""
        can_restore = not self.is_fullscreen
        has_piano = PIANO_VIEWER in self.shown_viewers()
        self.restore_buttons["video"].setVisible(
            can_restore and not self.visible_parts["video"] and not self.is_video_collapsed and bool(self.slots))
        for part in PIANO_PARTS:
            self.restore_buttons[part].setVisible(can_restore and has_piano and not self.visible_parts[part])
        self.viewer_restore_button.setVisible(can_restore and not self.slots)

    def is_part_shown(self, part: str) -> bool:
        """En pantalla completa se ve el video y, si va abajo, el teclado; las notas se ocultan. El teclado y las
        notas se ven solo con el visor de piano en el escenario."""
        if part == "video":
            return self.is_fullscreen or self.visible_parts["video"]
        if self.is_fullscreen:
            return part == "keyboard" and self.fullscreen_keyboard == "below"
        return PIANO_VIEWER in self.shown_viewers() and self.visible_parts[part]

    def update_video_rect(self) -> None:
        """Pasa a cada visualización dónde se ve el video, en sus propias coordenadas (misma x que el divisor)."""
        frame_width, frame_height = self.frame_size
        if self.is_part_shown("video"):
            rect = fit_video_rect(self.video_frame.width(), self.video_frame.height(), frame_width, frame_height)
            shared = VideoRect(rect.x, 0.0, rect.width, 0.0)
        else:
            rect, shared = None, None
        for widget in (self.keyboard, self.falling):
            widget.set_video_rect(shared)
        if rect is not None:
            top, height = overlay_keyboard_band(rect)
            self.video_frame.keyboard_band = (top, height)
            self.overlay_keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, height))
            self.floating_keyboard.keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, 0.0))
        self.video_frame.place_overlays()
