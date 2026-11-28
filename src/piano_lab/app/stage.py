"""Centro de la vista de obra: video, teclado y notas en un divisor vertical que se reordena según la vista
de notas (scroll: video, teclado, notas; falling: video, notas que caen, teclado). En pantalla completa el
transporte y, según lo elegido, un teclado sobre las teclas del video o un teclado flotante aparte van encima del
video. Con el mouse sobre el video aparece un botón de pantalla completa en la esquina."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QSlider, QSplitter, QStackedWidget,
    QVBoxLayout, QWidget,
)

from piano_lab.app import theme
from piano_lab.app.clock import PlaybackClock
from piano_lab.app.controls import ChipButton, IconButton, PanelCloseButton, SegmentedControl
from piano_lab.app.icons import icon
from piano_lab.app.live_text import bind_call, bind_text, bind_tooltip
from piano_lab.app.falling_roll import FallingRollWidget
from piano_lab.app.floating_keyboard import (
    FloatingKeyboard, PanelRect, aligned_rect, default_rect, denormalize_rect, normalize_rect,
)
from piano_lab.app.key_geometry import KeyboardCalibration, VideoRect, fit_video_rect
from piano_lab.app.keyboard import KeyboardWidget, OverlayKeyboard, VisualPalette
from piano_lab.app.notes_statistics import NotesStatisticsBar
from piano_lab.app.piano_roll import PianoRollWidget
from piano_lab.app.player import MpvVideoWidget
from piano_lab.app.transport import shortcut_tip as tip
from piano_lab.app.reset_default import enable_reset_on_right_click
from piano_lab.app.view_state import (
    DEFAULT_LOOKAHEAD_SECONDS, DEFAULT_NOTES_VISIBLE, DEFAULT_ROLL_MODE, DEFAULT_SPECTROGRAM_OPACITY_PERCENT,
    DEFAULT_STATISTICS_VISIBLE, MAX_LOOKAHEAD_SECONDS, MIN_LOOKAHEAD_SECONDS,
)

PARTS = ("video", "keyboard", "roll")
PART_ORDER = {"scroll": ("video", "keyboard", "roll"), "falling": ("video", "roll", "keyboard")}
DEFAULT_SIZES = {"scroll": [520, 104, 300], "falling": [460, 340, 112]}
KEYBOARD_MODES = ("full", "aligned", "manual")
OVERLAY_KEYBOARD_FALLBACK = 0.18
WHITE_KEY_LENGTH_RATIO = 6.0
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


def overlay_keyboard_band(video: VideoRect, calibration: KeyboardCalibration | None) -> tuple[float, float]:
    """(arriba, alto) del teclado del video en píxeles del widget; sin calibración, la franja inferior."""
    if calibration is None:
        height = video.height * OVERLAY_KEYBOARD_FALLBACK
        return video.y + video.height - height, height
    scale = video.height / calibration.frame_height
    top = video.y + calibration.line_y * scale
    length = calibration.white_key_step * WHITE_KEY_LENGTH_RATIO * scale
    bottom = min(video.y + video.height, top + length)
    return top, max(24.0, bottom - top)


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
        self.floating_aligned = False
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
        """Lugar del panel: el libre o, alineado con el video, de borde a borde conservando su altura y su alto."""
        if not self.floating_aligned:
            return self.free_floating_rect()
        if self.floating_geometry is not None:
            return aligned_rect(self.free_floating_rect(), self.width(), self.height())
        keyboard_top = self.keyboard_band[0] if self.keyboard_band is not None else None
        return default_rect(self.width(), self.height(), keyboard_top, is_full_width=True)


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
        labels = {"full": lambda: self.tr("Full width"), "aligned": lambda: self.tr("Aligned with the video"),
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
        self.set_mode("aligned")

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


class RollToolbar(QFrame):
    lookahead_requested = Signal(float)
    statistics_toggled = Signal(bool)
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.default_lookahead = DEFAULT_LOOKAHEAD_SECONDS
        self.setObjectName("RollToolbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.source_combo = QComboBox()
        bind_tooltip(self.source_combo, lambda: tip("cycle_source"))
        self.source_combo.setMinimumWidth(104)
        self.compare_check = ChipButton(lambda: self.tr("Compare"), "ph.git-diff", lambda: tip("toggle_compare"), True)
        self.compare_combo = QComboBox()
        self.compare_combo.setMinimumWidth(104)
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
        source_caption = QLabel()
        bind_text(source_caption, lambda: self.tr("Notes"))
        source_caption.setObjectName("Caption")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_3, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        for widget in (source_caption, self.source_combo, self.compare_check, self.compare_combo,
                       self.notes_check, self.spectrogram_check, self.spectrogram_slider):
            layout.addWidget(widget)
        layout.addStretch(1)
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

    def set_view_mode(self, mode: str) -> None:
        self.view_mode.set_current(mode)
        is_falling = mode == "falling"
        for widget in (self.lookahead_caption, self.lookahead_slider, self.lookahead_label):
            widget.setVisible(is_falling)
        for widget in (self.zoom_in_button, self.zoom_out_button):
            widget.setVisible(not is_falling)

    def set_default_lookahead(self, seconds: float) -> None:
        """Valor al que vuelve el deslizador con clic derecho: el de los ajustes."""
        self.default_lookahead = seconds

    def set_lookahead(self, seconds: float) -> None:
        self.lookahead_slider.blockSignals(True)
        self.lookahead_slider.setValue(round(seconds * 2))
        self.lookahead_slider.blockSignals(False)
        self.lookahead_label.setText(f"{seconds:.1f} s")


class Stage(QWidget):
    """Video, teclado y notas; guarda el modo, qué partes se ven y la geometría que comparten."""

    parts_changed = Signal()
    floating_geometry_changed = Signal(object)
    floating_aligned_changed = Signal(bool)
    close_requested = Signal(str)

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
        self.floating_keyboard.align_toggled.connect(self._on_floating_align_toggled)
        self.video_frame.close_requested.connect(lambda: self.close_requested.emit("video"))
        self.keyboard_strip.close_requested.connect(lambda: self.close_requested.emit("keyboard"))
        self.roll_toolbar.close_requested.connect(lambda: self.close_requested.emit("roll"))
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self._widgets = {"video": self.video_frame, "keyboard": self.keyboard_strip, "roll": self.roll_part}
        for name in PART_ORDER["scroll"]:
            self.splitter.addWidget(self._widgets[name])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)
        self.roll_mode = DEFAULT_ROLL_MODE
        self.visible_parts = {name: True for name in PARTS}
        self.is_fullscreen = False
        self.fullscreen_keyboard = "overlay"
        self.calibration: KeyboardCalibration | None = None
        self.is_floating_align_requested = False
        self.frame_size: tuple[int, int] = (1920, 1080)
        self.video_frame.resized.connect(self.update_video_rect)
        self.splitter.splitterMoved.connect(lambda _position, _index: self.update_video_rect())
        self.splitter.setSizes(DEFAULT_SIZES["scroll"])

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
        frame = self.video_frame
        if frame.floating_aligned:
            # Alineado solo cambian la altura y el alto; el lugar libre conserva su x y su ancho.
            free_x, _y, free_width, _height = normalize_rect(frame.free_floating_rect(), frame.width(), frame.height())
            geometry = (free_x, geometry[1], free_width, geometry[3])
        frame.floating_geometry = geometry
        self.floating_geometry_changed.emit(geometry)

    def _on_floating_align_toggled(self, is_aligned: bool) -> None:
        self.set_floating_aligned(is_aligned)
        self.floating_aligned_changed.emit(is_aligned)

    def set_floating_aligned(self, is_aligned: bool) -> None:
        """Alinear con las teclas del video; solo tiene efecto si la obra tiene calibración del teclado."""
        self.is_floating_align_requested = is_aligned
        self._apply_floating_alignment()

    def _apply_floating_alignment(self) -> None:
        has_calibration = self.calibration is not None
        is_aligned = self.is_floating_align_requested and has_calibration
        self.floating_keyboard.set_align_available(has_calibration)
        self.floating_keyboard.set_aligned(is_aligned)
        self.video_frame.floating_aligned = is_aligned
        self.update_video_rect()

    def set_calibration(self, calibration: KeyboardCalibration | None, frame_size: tuple[int, int] | None) -> None:
        self.calibration = calibration
        if calibration is not None:
            self.frame_size = (calibration.frame_width, calibration.frame_height)
        elif frame_size and frame_size[0] > 0 and frame_size[1] > 0:
            self.frame_size = frame_size
        for widget in (*self.visual_widgets(), self.floating_keyboard.keyboard):
            widget.set_calibration(calibration)
        self._apply_floating_alignment()

    def set_keyboard_mode(self, mode: str) -> None:
        for widget in (self.keyboard, self.falling):
            widget.set_geometry_mode(mode)
        self.keyboard_strip.set_mode(mode)

    def set_manual_alignment(self, alignment) -> None:
        for widget in self.visual_widgets():
            widget.set_manual_alignment(alignment)

    def set_roll_mode(self, mode: str) -> None:
        """Reordena las partes y recupera los tamaños de ese modo."""
        if mode == self.roll_mode and self.roll_stack.currentWidget() is (self.falling if mode == "falling" else self.roll):
            return
        self.roll_mode = mode
        self.roll_stack.setCurrentWidget(self.falling if mode == "falling" else self.roll)
        self.roll_toolbar.set_view_mode(mode)
        for position, name in enumerate(PART_ORDER[mode]):
            self.splitter.insertWidget(position, self._widgets[name])
        self.update_video_rect()

    def ordered_parts(self) -> tuple[str, ...]:
        return PART_ORDER[self.roll_mode]

    def sizes_by_part(self) -> list[int]:
        """Tamaños en el orden de PART_ORDER del modo actual."""
        return self.splitter.sizes()

    def apply_sizes(self, sizes: list[int]) -> None:
        self.splitter.setSizes(sizes or DEFAULT_SIZES[self.roll_mode])

    def set_part_visible(self, part: str, is_visible: bool) -> None:
        self.visible_parts[part] = is_visible
        self._apply_visibility()
        self.parts_changed.emit()

    def set_fullscreen(self, is_fullscreen: bool, keyboard_placement: str) -> None:
        self.is_fullscreen = is_fullscreen
        self.fullscreen_keyboard = keyboard_placement
        self._apply_visibility()

    def _apply_visibility(self) -> None:
        overlay = self.is_fullscreen and self.fullscreen_keyboard == "overlay"
        floating = self.is_fullscreen and self.fullscreen_keyboard == "floating"
        for name, widget in self._widgets.items():
            widget.setVisible(self.is_part_shown(name))
        self.overlay_keyboard.setVisible(overlay)
        self.video_frame.overlay_keyboard = self.overlay_keyboard if overlay else None
        self.floating_keyboard.setVisible(floating)
        self.video_frame.floating_keyboard = self.floating_keyboard if floating else None
        self.video_frame.set_fullscreen_state(self.is_fullscreen)
        self.keyboard_strip.set_closable(not self.is_fullscreen)
        if not any(self.is_part_shown(name) for name in PARTS):
            self.visible_parts["video"] = True
            self.video_frame.show()
        self.update_video_rect()

    def is_part_shown(self, part: str) -> bool:
        """En pantalla completa se ve el video y, si va abajo, el teclado; las notas se ocultan."""
        if not self.is_fullscreen:
            return self.visible_parts[part]
        if part == "video":
            return True
        return part == "keyboard" and self.fullscreen_keyboard == "below"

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
            top, height = overlay_keyboard_band(rect, self.calibration)
            self.video_frame.keyboard_band = (top, height)
            self.overlay_keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, height))
            self.overlay_keyboard.set_geometry_mode("aligned" if self.calibration is not None else "full")
            self.floating_keyboard.keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, 0.0))
        self.video_frame.place_overlays()
