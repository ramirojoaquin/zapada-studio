"""Progress bars and glyphs of the jobs, designed for the GPU drawn window.

Each repaint of a plain widget sends the whole window up to the GPU (docs/app.md, Performance), so: the determinate
bar animates with easing and repaints only when its fill changes by a pixel; the ring of a step, when its arc changes
by a degree; and the indeterminate ones (sweep and spinning ring) move with a single clock of ANIMATION_FPS frames
per second that runs only while something indeterminate is in view.
"""
from __future__ import annotations

import time

import shiboken6
from PySide6.QtCore import QEasingCurve, QObject, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.ui import theme
from zapada.app.ui.icons import solid_icon

ANIMATION_FPS = 24
EASE_MILLISECONDS = 320
SWEEP_SECONDS = 1.4
SWEEP_WIDTH = 0.32
SPIN_SECONDS = 1.1
RING_STEPS = 360

TONES = {
    "active": theme.ACCENT,
    "success": theme.SUCCESS,
    "danger": theme.DANGER,
    "muted": theme.TEXT_FAINT,
}


class AnimationClock(QObject):
    """A single timer for everything indeterminate: Qt merges the update() calls of one tick into a single frame."""

    _instance: AnimationClock | None = None

    def __init__(self) -> None:
        super().__init__()
        self._widgets: set[QWidget] = set()
        self._timer = QTimer(self)
        self._timer.setInterval(round(1000 / ANIMATION_FPS))
        self._timer.timeout.connect(self._tick)

    @classmethod
    def shared(cls) -> AnimationClock:
        if cls._instance is None:
            cls._instance = AnimationClock()
        return cls._instance

    def subscribe(self, widget: QWidget) -> None:
        self._widgets.add(widget)
        if not self._timer.isActive():
            self._timer.start()

    def unsubscribe(self, widget: QWidget) -> None:
        self._widgets.discard(widget)
        if not self._widgets:
            self._timer.stop()

    @property
    def is_running(self) -> bool:
        return self._timer.isActive()

    def _tick(self) -> None:
        """A widget deleted without being hidden first (its parent was destroyed) is dropped here."""
        for widget in list(self._widgets):
            if shiboken6.isValid(widget):
                widget.update()
            else:
                self.unsubscribe(widget)


class AnimatedWidget(QWidget):
    """It registers on the clock only while it is indeterminate and visible."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_indeterminate = False

    def _set_indeterminate(self, value: bool) -> None:
        if value == self._is_indeterminate:
            return
        self._is_indeterminate = value
        self._sync_clock()

    def _sync_clock(self) -> None:
        clock = AnimationClock.shared()
        if self._is_indeterminate and self.isVisible():
            clock.subscribe(self)
        else:
            clock.unsubscribe(self)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_clock()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        AnimationClock.shared().unsubscribe(self)

    def closeEvent(self, event) -> None:
        AnimationClock.shared().unsubscribe(self)
        super().closeEvent(event)


class ProgressTrack(AnimatedWidget):
    """Thin bar: determinate with smoothed progress, or a sweep when the step does not know its total."""

    def __init__(self, height: int = 4, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.target: float | None = 0.0
        self.shown = 0.0
        self.tone = "active"
        self._painted_pixels = -1
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(EASE_MILLISECONDS)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._on_animated)

    def set_state(self, fraction: float | None, tone: str = "active") -> None:
        """fraction None is indeterminate (it only animates with an active tone); going back is immediate."""
        if tone != self.tone:
            self.tone = tone
            self._painted_pixels = -1
            self.update()
        self._set_indeterminate(fraction is None and tone == "active")
        if fraction is None:
            self.target = None
            self._animation.stop()
            if tone != "active":
                self.update()
            return
        fraction = max(0.0, min(1.0, fraction))
        was_indeterminate = self.target is None
        self.target = fraction
        if was_indeterminate or fraction < self.shown or not self.isVisible():
            self._animation.stop()
            self._on_animated(fraction)
            return
        if abs(fraction - self.shown) < 1e-4:
            return
        self._animation.stop()
        self._animation.setStartValue(self.shown)
        self._animation.setEndValue(fraction)
        self._animation.start()

    def _on_animated(self, value) -> None:
        self.shown = float(value)
        pixels = round(self.shown * self.width())
        if pixels != self._painted_pixels:
            self.update()

    def resizeEvent(self, event) -> None:
        self._painted_pixels = -1
        super().resizeEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect())
        radius = bounds.height() / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.SURFACE_PRESSED)
        painter.drawRoundedRect(bounds, radius, radius)
        color = TONES[self.tone]
        if self.target is None and self.tone == "active":
            clip = QPainterPath()
            clip.addRoundedRect(bounds, radius, radius)
            painter.setClipPath(clip)
            phase = (time.monotonic() % SWEEP_SECONDS) / SWEEP_SECONDS
            eased = QEasingCurve(QEasingCurve.Type.InOutSine).valueForProgress(phase)
            width = bounds.width() * SWEEP_WIDTH
            left = -width + eased * (bounds.width() + width)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(left, 0, width, bounds.height()), radius, radius)
            self._painted_pixels = -1
        else:
            fraction = 1.0 if self.target is None else self.shown
            pixels = round(fraction * bounds.width())
            if pixels > 0:
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(0, 0, max(pixels, bounds.height()), bounds.height()), radius, radius)
            self._painted_pixels = pixels
        painter.end()


GLYPH_ICONS = {
    StepStatus.DONE: ("ph.check-circle-fill", theme.SUCCESS),
    StepStatus.FAILED: ("ph.x-circle-fill", theme.DANGER),
    StepStatus.SKIPPED: ("ph.check-circle", theme.TEXT_FAINT),
    StepStatus.CANCELLED: ("ph.minus-circle", theme.TEXT_FAINT),
    StepStatus.WAITING: ("ph.question", theme.ACCENT),
    JobStatus.QUEUED: ("ph.clock", theme.TEXT_MUTED),
    JobStatus.DONE: ("ph.check-circle-fill", theme.SUCCESS),
    JobStatus.FAILED: ("ph.x-circle-fill", theme.DANGER),
    JobStatus.CANCELLED: ("ph.minus-circle", theme.TEXT_FAINT),
}


class StatusGlyph(AnimatedWidget):
    """State of a step or job: pending (faint circle), running (ring with its fraction, or spinning if indeterminate),
    or the done, failed, skipped or cancelled icon. It also accepts custom icons."""

    def __init__(self, size: int = 16, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.state: object = StepStatus.PENDING
        self.fraction: float | None = None
        self._icon_key: tuple[str, str] | None = None
        self._ring_step = -1

    def sizeHint(self) -> QSize:
        return self.size()

    def set_state(self, state: object, fraction: float | None = None) -> None:
        is_running = state in (StepStatus.RUNNING, JobStatus.RUNNING)
        ring_step = -1 if fraction is None else round(fraction * RING_STEPS)
        if state == self.state and (not is_running or ring_step == self._ring_step) and self._icon_key is None:
            return
        self.state, self.fraction, self._icon_key, self._ring_step = state, fraction, None, ring_step
        self._set_indeterminate(is_running and fraction is None)
        self.update()

    def set_icon(self, name: str, color: QColor) -> None:
        """A fixed icon (for the pipeline states that are not a job's)."""
        key = (name, color.name(QColor.NameFormat.HexArgb))
        if key == self._icon_key:
            return
        self._icon_key, self.state = key, None
        self._set_indeterminate(False)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect())
        if self._icon_key is not None:
            name, color = self._icon_key
            solid_icon(name, QColor(color)).paint(painter, self.rect())
        elif self.state in GLYPH_ICONS:
            name, color = GLYPH_ICONS[self.state]
            solid_icon(name, color).paint(painter, self.rect())
        elif self.state in (StepStatus.RUNNING, JobStatus.RUNNING):
            self._paint_ring(painter, bounds)
        else:
            pen = QPen(theme.BORDER_STRONG, max(1.2, bounds.width() / 11))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inset = bounds.width() * 0.17
            painter.drawEllipse(bounds.adjusted(inset, inset, -inset, -inset))
        painter.end()

    def _paint_ring(self, painter: QPainter, bounds: QRectF) -> None:
        thickness = max(1.6, bounds.width() / 7.5)
        inset = bounds.width() * 0.12 + thickness / 2
        ring = bounds.adjusted(inset, inset, -inset, -inset)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(theme.with_alpha(theme.ACCENT, 60), thickness))
        painter.drawEllipse(ring)
        pen = QPen(theme.ACCENT, thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        if self.fraction is None:
            angle = (time.monotonic() % SPIN_SECONDS) / SPIN_SECONDS * 360
            painter.drawArc(ring, int((90 - angle) * 16), -100 * 16)
        else:
            span = max(0.02, self.fraction) * 360
            painter.drawArc(ring, 90 * 16, int(-span * 16))

