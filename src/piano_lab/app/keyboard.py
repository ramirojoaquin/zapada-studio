"""Teclado de 88 teclas dibujado con QPainter, y la base común de los widgets de visualización.

`VisualPalette` reúne todos los colores (el shell los asigna a los tokens del diseño), `HandNoteIndex` suma la
mano a `NoteIndex` y `VisualWidget` junta reloj, notas y geometría de teclas, que comparten `KeyboardWidget`
y la cascada de notas (falling_roll.py) para que sus columnas coincidan exactamente.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from piano_lab.app.clock import PlaybackClock
from piano_lab.app.key_geometry import (
    KeyboardCalibration, KeyGeometry, KeyRect, ManualAlignment, VideoRect, build_geometry,
    KEYBOARD_MODES, GeometryError,
)
from piano_lab.app.note_index import HIGHEST_PITCH, LOWEST_PITCH, NoteIndex, VisibleNotes, is_black_key

HAND_UNKNOWN = 0
HAND_RIGHT = 1
HAND_LEFT = 2
_HAND_CODES = {"R": HAND_RIGHT, "L": HAND_LEFT}

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(pitch: int) -> str:
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}"


def tr(text: str, context: str = "Visualization") -> str:
    return QCoreApplication.translate(context, text)


@dataclass
class VisualPalette:
    """Colores de las visualizaciones; los valores por omisión son un tema oscuro."""

    right_hand: QColor = field(default_factory=lambda: QColor("#f5a524"))
    left_hand: QColor = field(default_factory=lambda: QColor("#38bdf8"))
    neutral: QColor = field(default_factory=lambda: QColor("#b8c0d4"))
    compare: QColor = field(default_factory=lambda: QColor("#a78bfa"))
    background: QColor = field(default_factory=lambda: QColor("#0e1014"))
    lane_black: QColor = field(default_factory=lambda: QColor(0, 0, 0, 70))
    guide: QColor = field(default_factory=lambda: QColor(255, 255, 255, 26))
    measure_line: QColor = field(default_factory=lambda: QColor(255, 255, 255, 44))
    text_muted: QColor = field(default_factory=lambda: QColor("#7a8394"))
    white_key: QColor = field(default_factory=lambda: QColor("#f2f0eb"))
    white_key_shade: QColor = field(default_factory=lambda: QColor("#c9c5bb"))
    black_key: QColor = field(default_factory=lambda: QColor("#17191e"))
    black_key_top: QColor = field(default_factory=lambda: QColor("#3b3f49"))
    key_edge: QColor = field(default_factory=lambda: QColor("#07080a"))
    key_label: QColor = field(default_factory=lambda: QColor("#8f8b81"))
    pedal: QColor = field(default_factory=lambda: QColor("#b8c0d4"))
    handle: QColor = field(default_factory=lambda: QColor("#f8fafc"))

    def hand_color(self, hand: int) -> QColor:
        if hand == HAND_RIGHT:
            return self.right_hand
        if hand == HAND_LEFT:
            return self.left_hand
        return self.neutral


class HandVisibleNotes(VisibleNotes):
    """VisibleNotes con la mano de cada nota (0 desconocida, 1 derecha, 2 izquierda)."""

    hands: np.ndarray

    def __init__(self, base: VisibleNotes, hands: np.ndarray) -> None:
        super().__init__(base.starts, base.ends, base.pitches, base.velocities)
        object.__setattr__(self, "hands", hands)


class HandNoteIndex(NoteIndex):
    """NoteIndex que además conserva la mano; los widgets la usan para elegir el color."""

    def __init__(self, notes: list[dict]) -> None:
        super().__init__(notes)
        ordered = sorted(notes, key=lambda note: (note["start"], note["pitch"]))
        self.hands = np.array([_HAND_CODES.get(note.get("hand"), HAND_UNKNOWN) for note in ordered], dtype=np.int8)

    def visible(self, window_start: float, window_end: float) -> HandVisibleNotes:
        if len(self) == 0:
            return HandVisibleNotes(super().visible(window_start, window_end), self.hands)
        first = int(np.searchsorted(self.starts, window_start - self.longest_duration, side="left"))
        last = int(np.searchsorted(self.starts, window_end, side="right"))
        keep = self.ends[first:last] > window_start
        base = VisibleNotes(
            self.starts[first:last][keep], self.ends[first:last][keep], self.pitches[first:last][keep],
            self.velocities[first:last][keep],
        )
        return HandVisibleNotes(base, self.hands[first:last][keep])


def visible_hands(visible: VisibleNotes) -> list[int] | None:
    hands = getattr(visible, "hands", None)
    return None if hands is None else hands.tolist()


def velocity_strength(velocity: int) -> float:
    """Fuerza visual 0,45 a 1 según la velocidad MIDI; desconocida (0) es casi plena."""
    if velocity <= 0:
        return 0.92
    return 0.45 + 0.55 * min(velocity, 127) / 127


class VisualWidget(QWidget):
    """Base de KeyboardWidget y FallingRollWidget: reloj o tiempo propio, notas, paleta y geometría de teclas."""

    def __init__(self, clock: PlaybackClock | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._clock = clock
        self._time = 0.0
        self._index: NoteIndex | None = None
        self._second_index: NoteIndex | None = None
        self._palette = VisualPalette()
        self._mode = "aligned"
        self._calibration: KeyboardCalibration | None = None
        self._manual: ManualAlignment | None = None
        self._video_rect: VideoRect | None = None
        self._geometry: KeyGeometry | None = None
        self._geometry_version = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def bind_clock(self, clock: PlaybackClock | None) -> None:
        self._clock = clock
        self.update()

    def set_time(self, seconds: float) -> None:
        """Tiempo propio, usado si no hay reloj enlazado."""
        self._time = seconds
        self.update()

    def current_time(self) -> float:
        return self._clock.now() if self._clock is not None else self._time

    def set_notes(self, index: NoteIndex | None, second_index: NoteIndex | None = None) -> None:
        self._index = index
        self._second_index = second_index
        self.update()

    def set_palette(self, palette: VisualPalette) -> None:
        self._palette = palette
        self._palette_changed()

    def palette(self) -> VisualPalette:
        return self._palette

    def _palette_changed(self) -> None:
        self._invalidate_geometry()

    def set_geometry_mode(self, mode: str) -> None:
        """"full", "aligned" (calibración del video) o "manual" (referencias elegidas)."""
        if mode not in KEYBOARD_MODES:
            raise GeometryError(f"Modo de teclado desconocido: {mode}")
        self._mode = mode
        self._invalidate_geometry()

    def geometry_mode(self) -> str:
        return self._mode

    def set_calibration(self, calibration: KeyboardCalibration | None) -> None:
        self._calibration = calibration
        self._invalidate_geometry()

    def set_manual_alignment(self, alignment: ManualAlignment | None) -> None:
        self._manual = alignment
        self._invalidate_geometry()

    def manual_alignment(self) -> ManualAlignment | None:
        return self._manual

    def set_video_rect(self, video_rect: VideoRect | None) -> None:
        """Rectángulo (en píxeles de este widget) donde se ve el video; solo importan su x y su ancho."""
        self._video_rect = video_rect
        self._invalidate_geometry()

    def _invalidate_geometry(self) -> None:
        self._geometry = None
        self._geometry_version += 1
        self.update()

    def key_geometry(self) -> KeyGeometry:
        if self._geometry is None:
            self._geometry = build_geometry(
                self._mode, max(1, self.width()), self._calibration, self._manual, self._video_rect
            )
        return self._geometry

    def resizeEvent(self, event) -> None:
        self._invalidate_geometry()
        super().resizeEvent(event)


KEY_TOP_NORMAL = 5
BLACK_KEY_HEIGHT = 0.62
RELEASE_SECONDS = 0.22
HANDLE_RADIUS = 10
HANDLE_HIT_DISTANCE = 12
MIN_ALIGNMENT_SPAN = 0.2


def _mix(base: QColor, top: QColor, amount: float) -> QColor:
    return QColor(
        round(base.red() + (top.red() - base.red()) * amount),
        round(base.green() + (top.green() - base.green()) * amount),
        round(base.blue() + (top.blue() - base.blue()) * amount),
    )


class KeyboardWidget(VisualWidget):
    """Teclado de 88 teclas; las pulsadas se iluminan con el color de su mano."""

    key_clicked = Signal(int)
    alignment_changed = Signal(object)
    alignment_committed = Signal(object)
    alignment_reset = Signal()

    def __init__(self, clock: PlaybackClock | None = None, parent: QWidget | None = None) -> None:
        super().__init__(clock, parent)
        self._style = "normal"
        self._pedal: list[tuple[float, float]] = []
        self._is_editing = False
        self._drag_side: str | None = None
        self._drag_start_x = 0.0
        self._drag_start_edge = 0.0
        self._static: QPixmap | None = None
        self._static_key: tuple | None = None
        self._label_font = QFont()
        self._label_font.setPixelSize(9)
        self.setMinimumHeight(48)
        self.setMouseTracking(True)

    def sizeHint(self) -> QSize:
        return QSize(880, 96)

    def set_style(self, style: str) -> None:
        """"normal" (teclado opaco) u "overlay" (translúcido, para dibujar sobre el teclado del video)."""
        if style not in ("normal", "overlay"):
            raise ValueError(f"Estilo de teclado desconocido: {style}")
        self._style = style
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, style == "overlay")
        self.update()

    def style_name(self) -> str:
        return self._style

    def set_pedal(self, spans: list[dict] | None) -> None:
        """Tramos de pedal de notes.json ({"start", "end"}); None o vacío oculta el indicador."""
        self._pedal = sorted((float(span["start"]), float(span["end"])) for span in spans or [])
        self.update()

    def is_pedal_down(self, seconds: float) -> bool:
        return any(start <= seconds < end for start, end in self._pedal)

    def set_alignment_editing(self, is_editing: bool) -> None:
        self._is_editing = is_editing
        self._drag_side = None
        self.setToolTip(
            tr("Drag the handles to align the keyboard with the video. Double click a handle to reset.")
            if is_editing else ""
        )
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def is_alignment_editing(self) -> bool:
        return self._is_editing

    def _palette_changed(self) -> None:
        self._static = None
        super()._palette_changed()

    def _key_top(self) -> float:
        return KEY_TOP_NORMAL if self._style == "normal" else 0.0

    def _black_bottom(self) -> float:
        top = self._key_top()
        return top + (self.height() - top) * BLACK_KEY_HEIGHT

    def _key_path(self, rect: KeyRect, is_black: bool, inset: float = 0.5) -> QPainterPath:
        """Tecla con las esquinas de abajo redondeadas; arriba queda recta (sube hasta el borde del teclado)."""
        top = self._key_top()
        bottom = self._black_bottom() if is_black else float(self.height())
        radius = min(3.0, rect.width / 3)
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect.x + inset, top - radius, rect.width - 2 * inset,
                                   bottom - top + radius - (0.5 if is_black else 1.0)), radius, radius)
        return path

    def _build_static(self) -> QPixmap:
        palette = self._palette
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(palette.background if self._style == "normal" else Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        geometry = self.key_geometry()
        height = float(self.height())
        top = self._key_top()
        overlay = self._style == "overlay"
        if overlay:
            # Sobre el video solo una línea muy tenue arriba: las teclas son las del propio video.
            painter.fillRect(QRectF(0, 0, self.width(), 1), QColor(255, 255, 255, 30))
            painter.end()
            return pixmap
        fallboard = QLinearGradient(0, 0, 0, top)
        fallboard.setColorAt(0, QColor(0, 0, 0))
        fallboard.setColorAt(1, palette.key_edge)
        painter.fillRect(QRectF(0, 0, self.width(), top), fallboard)
        painter.setFont(self._label_font)
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            rect = geometry.key(pitch)
            if rect.is_black or rect.width <= 0:
                continue
            path = self._key_path(rect, False)
            shade = QLinearGradient(0, top, 0, height)
            shade.setColorAt(0, palette.white_key)
            shade.setColorAt(0.82, palette.white_key)
            shade.setColorAt(1, palette.white_key_shade)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawPath(path)
            if pitch % 12 == 0 and rect.width >= 14:
                painter.setPen(palette.key_label)
                painter.drawText(QRectF(rect.x, height - 15, rect.width, 13), Qt.AlignmentFlag.AlignCenter, pitch_name(pitch))
        for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
            rect = geometry.key(pitch)
            if not rect.is_black or rect.width <= 0:
                continue
            self._paint_static_black(painter, rect)
        painter.end()
        return pixmap

    def _paint_static_black(self, painter: QPainter, rect: KeyRect) -> None:
        palette = self._palette
        path = self._key_path(rect, True, inset=0.0)
        bottom = self._black_bottom()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.key_edge)
        painter.drawPath(path)
        face = QLinearGradient(0, self._key_top(), 0, bottom)
        face.setColorAt(0, palette.black_key)
        face.setColorAt(0.8, palette.black_key)
        face.setColorAt(1, palette.black_key_top)
        painter.setBrush(face)
        painter.drawPath(self._black_face_path(rect))

    def _black_face_path(self, rect: KeyRect) -> QPainterPath:
        """Cara superior de la tecla negra, más angosta que su borde para dar relieve."""
        top = self._key_top()
        bottom = self._black_bottom() - 3.5
        side = min(1.5, rect.width / 6)
        radius = min(2.0, rect.width / 4)
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect.x + side, top - radius, rect.width - 2 * side, bottom - top + radius), radius, radius)
        return path

    def _static_pixmap(self) -> QPixmap:
        key = (self.width(), self.height(), self.devicePixelRatioF(), self._geometry_version, self._style)
        if self._static is None or self._static_key != key:
            self._static = self._build_static()
            self._static_key = key
        return self._static

    def _lit_keys(self, now: float) -> dict[int, tuple[int, float]]:
        """Altura -> (mano, intensidad 0 a 1) de las teclas sonando o en su breve desvanecimiento."""
        lit: dict[int, tuple[int, float]] = {}
        if self._index is None or len(self._index) == 0:
            return lit
        visible = self._index.visible(now - RELEASE_SECONDS, now)
        hands = visible_hands(visible)
        for position, (start, end, pitch, velocity) in enumerate(zip(
            visible.starts.tolist(), visible.ends.tolist(), visible.pitches.tolist(), visible.velocities.tolist()
        )):
            if start > now:
                continue
            fade = 1.0 if end > now else 1.0 - (now - end) / RELEASE_SECONDS
            intensity = velocity_strength(velocity) * fade
            if intensity > lit.get(pitch, (0, 0.0))[1]:
                lit[pitch] = (hands[position] if hands else HAND_UNKNOWN, intensity)
        return lit

    def _compare_pitches(self, now: float) -> set[int]:
        if self._second_index is None or len(self._second_index) == 0:
            return set()
        return self._second_index.sounding_pitches(now)

    def _lit_white_path(self, geometry: KeyGeometry, pitch: int) -> QPainterPath:
        """Tecla blanca sin las zonas tapadas por las negras vecinas."""
        path = self._key_path(geometry.key(pitch), False)
        for neighbor in (pitch - 1, pitch + 1):
            if LOWEST_PITCH <= neighbor <= HIGHEST_PITCH and is_black_key(neighbor) and geometry.is_visible(neighbor):
                black = geometry.key(neighbor)
                cover = QPainterPath()
                cover.addRect(QRectF(black.x, 0, black.width, self._black_bottom()))
                path = path.subtracted(cover)
        return path

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.drawPixmap(0, 0, self._static_pixmap())
        now = self.current_time()
        geometry = self.key_geometry()
        lit = self._lit_keys(now)
        overlay = self._style == "overlay"
        for pitch, (hand, intensity) in lit.items():
            if is_black_key(pitch) or not geometry.is_visible(pitch):
                continue
            self._paint_lit_key(painter, geometry, pitch, hand, intensity, overlay)
        for pitch, (hand, intensity) in lit.items():
            if is_black_key(pitch) and geometry.is_visible(pitch):
                self._paint_lit_key(painter, geometry, pitch, hand, intensity, overlay)
        for pitch in self._compare_pitches(now):
            if geometry.is_visible(pitch):
                rect = geometry.key(pitch)
                bottom = self._black_bottom() - 4 if rect.is_black else self.height() - 1
                painter.fillRect(QRectF(rect.x + 1.5, bottom - 5, max(1.0, rect.width - 3), 4), self._palette.compare)
        self._paint_pedal(painter, now)
        if self._is_editing:
            self._paint_handles(painter)
        painter.end()

    def _paint_lit_key(self, painter: QPainter, geometry: KeyGeometry, pitch: int, hand: int, intensity: float,
                       overlay: bool) -> None:
        rect = geometry.key(pitch)
        palette = self._palette
        color = palette.hand_color(hand)
        height = float(self.height())
        top = self._key_top()
        if rect.is_black:
            bottom = self._black_bottom()
            path = self._black_face_path(rect)
            base = palette.black_key
        else:
            bottom = height
            path = self._lit_white_path(geometry, pitch)
            base = palette.white_key
        painter.setPen(Qt.PenStyle.NoPen)
        if overlay:
            fill = QColor(color)
            fill.setAlpha(round(80 + 150 * intensity))
            glow = QLinearGradient(0, top, 0, bottom)
            glow.setColorAt(0, QColor(255, 255, 255, round(30 * intensity)))
            glow.setColorAt(1, fill)
            painter.setBrush(glow)
        else:
            body = _mix(base, color, (0.5 + 0.5 * intensity) if rect.is_black else 0.35 + 0.65 * intensity)
            gradient = QLinearGradient(0, top, 0, bottom)
            gradient.setColorAt(0, body.darker(112))
            gradient.setColorAt(0.75, body)
            gradient.setColorAt(1, body.lighter(112))
            painter.setBrush(gradient)
        painter.drawPath(path)

    def _paint_pedal(self, painter: QPainter, now: float) -> None:
        if not self._pedal or self._style != "normal":
            return
        color = QColor(self._palette.pedal) if self.is_pedal_down(now) else QColor(255, 255, 255, 22)
        painter.fillRect(QRectF(0, 0, self.width(), 1), color)

    def current_alignment(self) -> ManualAlignment:
        """Alineación efectiva en coordenadas normalizadas del video, sea cual sea el modo actual."""
        if self._mode == "manual" and self._manual is not None:
            return self._manual
        geometry = self.key_geometry()
        video = self._video_rect or VideoRect(0.0, 0.0, float(self.width()), 0.0)
        left = (geometry.edge_position(LOWEST_PITCH, "left") - video.x) / video.width
        right = (geometry.edge_position(HIGHEST_PITCH, "right") - video.x) / video.width
        return ManualAlignment(left, right)

    def _handle_positions(self) -> dict[str, float]:
        geometry = self.key_geometry()
        alignment = self.current_alignment()
        return {
            "left": geometry.edge_position(alignment.left_pitch, "left"),
            "right": geometry.edge_position(alignment.right_pitch, "right"),
        }

    def _paint_handles(self, painter: QPainter) -> None:
        palette = self._palette
        height = float(self.height())
        for side, edge in self._handle_positions().items():
            x = min(max(edge, HANDLE_RADIUS), self.width() - HANDLE_RADIUS)
            painter.setPen(QPen(palette.handle, 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, height))
            painter.setPen(QPen(QColor(0, 0, 0, 160), 1))
            painter.setBrush(palette.handle)
            center = QPointF(x, height / 2)
            painter.drawEllipse(center, HANDLE_RADIUS, HANDLE_RADIUS)
            painter.setPen(QPen(QColor(20, 22, 28), 1.5))
            painter.drawLine(QPointF(x - 2, height / 2 - 3), QPointF(x - 2, height / 2 + 3))
            painter.drawLine(QPointF(x + 2, height / 2 - 3), QPointF(x + 2, height / 2 + 3))

    def _handle_at(self, x: float) -> str | None:
        closest: tuple[float, str] | None = None
        for side, edge in self._handle_positions().items():
            visible_x = min(max(edge, HANDLE_RADIUS), self.width() - HANDLE_RADIUS)
            distance = abs(x - visible_x)
            if distance <= HANDLE_HIT_DISTANCE and (closest is None or distance < closest[0]):
                closest = (distance, side)
        return closest[1] if closest else None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        if self._is_editing:
            side = self._handle_at(x)
            if side is not None:
                self._drag_side = side
                self._drag_start_x = x
                self._drag_start_edge = self._handle_positions()[side]
                return
        pitch = self.key_geometry().pitch_at(x, in_black_zone=event.position().y() <= self._black_bottom())
        if pitch is not None:
            self.key_clicked.emit(pitch)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        x = event.position().x()
        if self._drag_side is not None:
            self._drag_to(x)
        elif self._is_editing:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._handle_at(x) else Qt.CursorShape.ArrowCursor)

    def _drag_to(self, x: float) -> None:
        video = self._video_rect or VideoRect(0.0, 0.0, float(self.width()), 0.0)
        position = (self._drag_start_edge + (x - self._drag_start_x) - video.x) / video.width
        current = self.current_alignment()
        if self._drag_side == "left":
            updated = current.with_left(min(position, current.right_x - MIN_ALIGNMENT_SPAN))
        else:
            updated = current.with_right(max(position, current.left_x + MIN_ALIGNMENT_SPAN))
        self._mode = "manual"
        self._manual = updated
        self._invalidate_geometry()
        self.alignment_changed.emit(updated)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_side is not None:
            self._drag_side = None
            self.alignment_committed.emit(self.current_alignment())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._is_editing and event.button() == Qt.MouseButton.LeftButton and self._handle_at(event.position().x()):
            self._drag_side = None
            self._manual = None
            self._mode = "aligned" if self._calibration is not None else "full"
            self._invalidate_geometry()
            self.alignment_reset.emit()
