"""The video panel and what floats over it: in full screen the controls (with the transport), the viewers and the
keyboard; the corner button and the keyboard strip that aligns with the keys of the video."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget

from zapada.app.player.mpv_video import MpvVideoWidget
from zapada.app.player.transport import shortcut_tip as tip
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, PanelCloseButton
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_text, bind_tooltip
from zapada.app.viewers.piano.floating_keyboard import (
    FloatingKeyboard,
    PanelRect,
    clamp_rect,
    default_rect,
    denormalize_rect,
)
from zapada.app.viewers.piano.keyboard import KeyboardWidget, OverlayKeyboard, visual_palette
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.keyboard_geometry import KEYBOARD_MODES, VideoRect

OVERLAY_KEYBOARD_FALLBACK = 0.18
TRANSPORT_OVERLAY_MARGIN = 16
CORNER_BUTTON_MARGIN = 14
CORNER_BUTTON_SIZE = 36
CORNER_FADE_MS = 160
# In full screen the viewers over the video take this share of its height, at the bottom.
OVERLAY_STAGE_SHARE = 0.42


def overlay_keyboard_band(video: VideoRect) -> tuple[float, float]:
    """(top, height) of the full screen keyboard in widget pixels: the bottom strip of the video."""
    height = video.height * OVERLAY_KEYBOARD_FALLBACK
    return video.y + video.height - height, height


class VideoFrame(QWidget):
    """Container of the video with overlaid children (transport and full screen keyboard)."""

    resized = Signal()
    mouse_moved = Signal()
    fullscreen_toggled = Signal()
    close_requested = Signal()

    def __init__(self, video: MpvVideoWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.video = video
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        theme.bind_style_sheet(self, lambda: f"background: {theme.BACKGROUND.name()};")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(video)
        self.setMouseTracking(True)
        video.installEventFilter(self)
        self.overlay_transport: QWidget | None = None
        self.overlay_stage: QWidget | None = None
        self.overlay_keyboard: OverlayKeyboard | None = None
        self.floating_keyboard: FloatingKeyboard | None = None
        self.floating_geometry: tuple[float, float, float, float] | None = None
        self.keyboard_band: tuple[float, float] | None = None
        # The corner buttons form a group that appears and goes away together: close the video and full screen.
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
        # A work without video (audio or MIDI) covers the video, which stays visible so mpv can load the audio.
        self.placeholder = QLabel(self)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        theme.bind_style_sheet(self.placeholder,
                               lambda: f"background: {theme.BACKGROUND.name()}; color: {theme.TEXT_FAINT.name()};")
        bind_text(self.placeholder, lambda: self.tr("Audio only: this work has no video"))
        self.placeholder.hide()

    def set_has_video(self, has_video: bool) -> None:
        self.placeholder.setVisible(not has_video)
        self.place_overlays()

    def set_fullscreen_state(self, is_fullscreen: bool) -> None:
        """The corner button enters or leaves full screen depending on the state; closing the video does not go
        there."""
        self._is_fullscreen = is_fullscreen
        self.close_button.setVisible(not is_fullscreen)
        self.corner_button.setIcon(icon("ph.corners-in" if is_fullscreen else "ph.corners-out", theme.TEXT))
        self.corner_button.setToolTip(tip("exit_fullscreen" if is_fullscreen else "toggle_fullscreen"))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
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
        """Appears with the mouse over it and goes away by itself after 2.5 s still."""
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
        # Opaque, the effect is no longer needed, and over the OpenGL video it can stop compositing.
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
        bottom = self.height()
        if self.overlay_keyboard is not None and self.keyboard_band is not None:
            top, height = self.keyboard_band
            self.overlay_keyboard.setGeometry(0, int(top), self.width(), int(height))
            bottom = int(top)
        if self.overlay_stage is not None:
            # Above the keyboard over the keys of the video, so both are seen.
            height = int(self.height() * OVERLAY_STAGE_SHARE)
            self.overlay_stage.setGeometry(0, max(bottom - height, 0), self.width(), min(height, bottom))
            self.overlay_stage.raise_()
        if self.floating_keyboard is not None:
            self.floating_keyboard.area_bottom = self.floating_area_bottom()
            self.floating_keyboard.set_panel_rect(self.floating_rect())
            self.floating_keyboard.raise_()
        if self.overlay_transport is not None:
            self.overlay_transport.raise_()
        self.corner_group.adjustSize()
        self.corner_group.move(self.width() - self.corner_group.width() - CORNER_BUTTON_MARGIN, CORNER_BUTTON_MARGIN)
        self.corner_group.raise_()

    def free_floating_rect(self) -> PanelRect:
        """Free place of the floating keyboard: the saved one or, without one, the default above the keyboard of the
        video."""
        if self.floating_geometry is not None:
            return denormalize_rect(self.floating_geometry, self.width(), self.height())
        keyboard_top = self.keyboard_band[0] if self.keyboard_band is not None else None
        return default_rect(self.width(), self.height(), keyboard_top)

    def floating_area_bottom(self) -> float | None:
        """With the viewers over the video, the floating keyboard stays above them (it never covers the viewer)."""
        return float(self.overlay_stage.y()) if self.overlay_stage is not None else None

    def floating_rect(self) -> PanelRect:
        bottom = self.floating_area_bottom()
        if bottom is None:
            return self.free_floating_rect()
        if self.floating_geometry is None:
            return default_rect(self.width(), bottom, bottom)
        return clamp_rect(denormalize_rect(self.floating_geometry, self.width(), self.height()), self.width(), bottom)


class KeyboardStrip(QWidget):
    """Horizontal keyboard with a menu (right click or button) for the width and the alignment with the video."""

    mode_requested = Signal(str)
    align_toggled = Signal(bool)
    reset_requested = Signal()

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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.keyboard)
        self.setMinimumHeight(48)
        self.set_mode("full")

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
        self.menu_button.move(self.width() - self.menu_button.width() - theme.SPACE_1, theme.SPACE_1)
        self.menu_button.raise_()
