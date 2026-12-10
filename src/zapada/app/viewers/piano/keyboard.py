"""Teclado de 88 teclas dibujado por GPU (gpu.py), y la base común de las visualizaciones.

`VisualPalette` reúne todos los colores (el shell los asigna a los tokens del diseño), `HandNoteIndex` suma la
mano a `NoteIndex` y `VisualScene` junta reloj, notas y geometría de teclas, que comparten `KeyboardScene`
y la cascada de notas (falling_roll.py) para que sus columnas coincidan exactamente. Una escena se dibuja en
su propio widget QRhi (`VisualWidget`) o dentro de otro (`DetachedSurface`, el teclado sobre el video).
"""
from __future__ import annotations

import math
import time
import weakref
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch, RhiCanvas, TextAtlas, new_layer, premultiplied
from zapada.app.ui.live_text import on_language_change
from zapada.app.viewers.note_index import (
    HAND_LEFT,
    HAND_RIGHT,
    HAND_UNKNOWN,
    HIGHEST_PITCH,
    LOWEST_PITCH,
    NoteArrays,
    NoteIndex,
    VisibleNotes,
    is_black_key,
)
from zapada.app.viewers.piano.finger_labels import (
    DIGIT_WIDTH,
    FINGER_COLOR,
    FINGER_KEY_COLOR,
    MIN_KEY_WIDTH,
    finger_font,
    fingers_at,
)
from zapada.app.viewers.piano.key_geometry import (
    KEYBOARD_MODES,
    GeometryError,
    KeyGeometry,
    KeyRect,
    ManualAlignment,
    VideoRect,
    build_geometry,
)
from zapada.app.viewers.viewer_engine import OffscreenSurface
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.piano_fingering import suggest_fingering

# Códigos de "mano" que usa el modo de espera para colorear las teclas tocadas por el usuario.
FEEDBACK_CORRECT = 3
FEEDBACK_WRONG = 4
PULSE_RADIANS_PER_SECOND = 7.0
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(pitch: int) -> str:
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}"


def tr(text: str, context: str = "Visualization") -> str:
    return QCoreApplication.translate(context, text)


PEDAL_BADGE_FONT_PIXELS = 12
PEDAL_BADGE_TEXT = "Ped."
PEDAL_BADGE_HEIGHT = 17.0  # alto de la etiqueta "Ped." en la franja de arriba, fuera de las teclas
PEDAL_BADGE_PADDING = 7.0
PEDAL_BADGE_MARGIN = 6.0


@dataclass
class VisualPalette:
    """Colores de las visualizaciones; los valores por omisión son copias de los tokens del tema vigente."""

    right_hand: QColor = field(default_factory=lambda: QColor(theme.ACCENT))
    left_hand: QColor = field(default_factory=lambda: QColor(theme.SKY))
    neutral: QColor = field(default_factory=lambda: QColor(theme.TEXT_MUTED))
    compare: QColor = field(default_factory=lambda: QColor(theme.VIOLET))
    background: QColor = field(default_factory=lambda: QColor(theme.BACKGROUND))
    lane_black: QColor = field(default_factory=lambda: QColor(theme.LANE_BLACK))
    guide: QColor = field(default_factory=lambda: QColor(theme.KEY_GUIDE))
    measure_line: QColor = field(default_factory=lambda: QColor(theme.KEY_MEASURE_LINE))
    text_muted: QColor = field(default_factory=lambda: QColor(theme.TEXT_FAINT))
    white_key: QColor = field(default_factory=lambda: QColor(theme.KEY_WHITE))
    white_key_shade: QColor = field(default_factory=lambda: QColor(theme.KEY_WHITE_SHADE))
    black_key: QColor = field(default_factory=lambda: QColor(theme.KEY_BLACK))
    black_key_top: QColor = field(default_factory=lambda: QColor(theme.KEY_BLACK_TOP))
    key_edge: QColor = field(default_factory=lambda: QColor(theme.KEY_EDGE))
    fallboard: QColor = field(default_factory=lambda: QColor(theme.KEY_FALLBOARD))
    fallboard_edge: QColor = field(default_factory=lambda: QColor(theme.KEY_FALLBOARD_EDGE))
    key_label: QColor = field(default_factory=lambda: QColor(theme.KEY_LABEL))
    pedal: QColor = field(default_factory=lambda: QColor(theme.TEXT_MUTED))
    handle: QColor = field(default_factory=lambda: QColor(theme.PLAYHEAD))
    handle_outline: QColor = field(default_factory=lambda: QColor(theme.HANDLE_OUTLINE))
    handle_grip: QColor = field(default_factory=lambda: QColor(theme.HANDLE_GRIP))
    pedal_off: QColor = field(default_factory=lambda: QColor(theme.GRID_SOFT))
    correct: QColor = field(default_factory=lambda: QColor(theme.SUCCESS))
    wrong: QColor = field(default_factory=lambda: QColor(theme.DANGER))

    def hand_color(self, hand: int) -> QColor:
        if hand == HAND_RIGHT:
            return self.right_hand
        if hand == HAND_LEFT:
            return self.left_hand
        if hand == FEEDBACK_CORRECT:
            return self.correct
        if hand == FEEDBACK_WRONG:
            return self.wrong
        return self.neutral


class HandVisibleNotes(VisibleNotes):
    """VisibleNotes con la mano de cada nota (0 desconocida, 1 derecha, 2 izquierda)."""

    hands: np.ndarray

    def __init__(self, base: VisibleNotes, hands: np.ndarray) -> None:
        super().__init__(base.starts, base.ends, base.pitches, base.velocities)
        object.__setattr__(self, "hands", hands)


class HandNoteIndex(NoteIndex):
    """NoteIndex que además conserva la mano; los widgets la usan para elegir el color."""

    def _assign(self, arrays: NoteArrays) -> None:
        super()._assign(arrays)
        self.hands = arrays.hands
        self._fingers: np.ndarray | None = None

    def take(self, positions: np.ndarray) -> HandVisibleNotes:
        return HandVisibleNotes(super().take(positions), self.hands[positions])

    def set_hands(self, positions: np.ndarray, codes: np.ndarray | int) -> None:
        """Cambia la mano de las notas en esas posiciones, en el mismo arreglo (los dibujos la leen en cada cuadro)."""
        self.hands[positions] = codes
        self._fingers = None

    def fingers(self) -> np.ndarray:
        """Dedo sugerido (1 a 5; 0 sin dedo) de cada nota. Se calcula la primera vez que se pide y otra vez si cambia
        la mano de alguna nota."""
        if self._fingers is None:
            self._fingers = suggest_fingering(self.starts, self.ends, self.pitches, self.hands)
        return self._fingers

    def hand_counts(self) -> tuple[int, int]:
        """Notas de la mano izquierda y de la derecha."""
        return int(np.count_nonzero(self.hands == HAND_LEFT)), int(np.count_nonzero(self.hands == HAND_RIGHT))


def visible_hands(visible: VisibleNotes) -> list[int] | None:
    hands = getattr(visible, "hands", None)
    return None if hands is None else hands.tolist()


def velocity_strength(velocity: int) -> float:
    """Fuerza visual 0,45 a 1 según la velocidad MIDI; desconocida (0) es casi plena."""
    if velocity <= 0:
        return 0.92
    return 0.45 + 0.55 * min(velocity, 127) / 127


class VisualScene:
    """Estado común de KeyboardWidget y FallingRollWidget: reloj o tiempo propio, notas, paleta y geometría de
    teclas. No es un widget: usa width(), height(), devicePixelRatioF() y update() de la superficie que la
    dibuja, que puede ser su propio widget QRhi o, para el teclado sobre el video, el widget del video."""

    def _init_visual(self, clock: PlaybackClock | None) -> None:
        self._clock = clock
        self._time = 0.0
        self._index: NoteIndex | None = None
        self._second_index: NoteIndex | None = None
        self.transpose_semitones = 0
        self._palette = VisualPalette()
        self._mode = "full"
        self._manual: ManualAlignment | None = None
        self._video_rect: VideoRect | None = None
        self._geometry: KeyGeometry | None = None
        self._geometry_version = 0
        self._painted_geometry: KeyGeometry | None = None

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

    def set_transpose(self, semitones: int) -> None:
        """Muestra todo `semitones` semitonos más arriba (o abajo), como suena; los datos no se tocan."""
        self.transpose_semitones = semitones
        self.update()

    def set_palette(self, palette: VisualPalette) -> None:
        self._palette = palette
        self._palette_changed()

    def palette(self) -> VisualPalette:
        return self._palette

    def _palette_changed(self) -> None:
        self._geometry_version += 1
        self.update()

    def set_geometry_mode(self, mode: str) -> None:
        """"full" o "manual" (referencias elegidas)."""
        if mode not in KEYBOARD_MODES:
            raise GeometryError(f"Modo de teclado desconocido: {mode}")
        self._mode = mode
        self._invalidate_geometry()

    def geometry_mode(self) -> str:
        return self._mode

    def set_manual_alignment(self, alignment: ManualAlignment | None) -> None:
        self._manual = alignment
        self._invalidate_geometry()

    def manual_alignment(self) -> ManualAlignment | None:
        return self._manual

    def set_video_rect(self, video_rect: VideoRect | None) -> None:
        """Rectángulo (en píxeles de esta superficie) donde se ve el video; solo importan su x y su ancho."""
        self._video_rect = video_rect
        self._invalidate_geometry()

    def _invalidate_geometry(self) -> None:
        self._geometry = None
        self.update()

    def key_geometry(self) -> KeyGeometry:
        if self._geometry is None:
            geometry = build_geometry(
                self._mode, max(1, self.width()), self._manual, self._video_rect
            )
            if self._painted_geometry is None or geometry.layout() != self._painted_geometry.layout():
                self._geometry_version += 1
            self._geometry = self._painted_geometry = geometry
        return self._geometry

    def geometry_version(self) -> int:
        """Cambia solo si las teclas quedan en otro lugar (o cambia la paleta): reabrir la misma obra o volver a
        poner el mismo modo no repinta ni vuelve a subir las capas fijas."""
        self.key_geometry()
        return self._geometry_version


class VisualWidget(VisualScene, RhiCanvas):
    """Widget QRhi de una escena visual; la geometría de teclas se rehace al cambiar de tamaño."""

    def __init__(self, clock: PlaybackClock | None = None, parent: QWidget | None = None) -> None:
        RhiCanvas.__init__(self, parent)
        self._init_visual(clock)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def resizeEvent(self, event) -> None:
        self._invalidate_geometry()
        super().resizeEvent(event)


class DetachedSurface:
    """Lugar dentro de otro widget (el anfitrión) donde se dibuja una escena sin widget propio.

    Imita la parte de QWidget que usan la escena y el escenario: geometría, visibilidad y update(). El anfitrión
    guarda la escena para dibujarla, así que la escena lo mira por una referencia débil: una fuerte cerraría un
    ciclo y el anfitrión cerrado quedaría esperando al recolector de basura."""

    def _init_surface(self, host: QWidget) -> None:
        self._host = weakref.proxy(host)
        self._rect = QRect()
        self._is_visible = False

    def width(self) -> int:
        return self._rect.width()

    def height(self) -> int:
        return self._rect.height()

    def geometry(self) -> QRect:
        return QRect(self._rect)

    def devicePixelRatioF(self) -> float:
        return self._host.devicePixelRatioF()

    def setGeometry(self, x: int, y: int, width: int, height: int) -> None:
        rect = QRect(x, y, width, height)
        if rect == self._rect:
            return
        is_resized = rect.size() != self._rect.size()
        self._rect = rect
        if is_resized:
            self._invalidate_geometry()
        self.update()

    def isVisible(self) -> bool:
        return self._is_visible

    def setVisible(self, is_visible: bool) -> None:
        if is_visible != self._is_visible:
            self._is_visible = is_visible
            self._host.update()

    def show(self) -> None:
        self.setVisible(True)

    def hide(self) -> None:
        self.setVisible(False)

    def update(self) -> None:
        if self._is_visible:
            self._host.update()




def pedal_badge_font() -> QFont:
    font = QFont()
    font.setPixelSize(PEDAL_BADGE_FONT_PIXELS)
    font.setWeight(QFont.Weight.DemiBold)
    return font


KEY_TOP_NORMAL = 22  # franja de arriba: la línea del pedal de la partitura y la etiqueta "Ped." en vivo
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


class KeyboardScene(VisualScene):
    """Teclado de 88 teclas; las pulsadas se iluminan con el color de su mano.

    Lo fijo (teclas en reposo) y las formas de las teclas (máscara: blancas alternadas en los canales rojo y
    azul, caras de las negras en el verde) se pintan con QPainter en imágenes que solo se rehacen cuando cambia
    la geometría; por cuadro solo se agregan cuadriláteros: uno por tecla encendida con su degradado."""

    def _init_keyboard(self, texture_prefix: str) -> None:
        self._style = "normal"
        self._pedal: list[tuple[float, float]] = []
        self._is_editing = False
        self._texture_prefix = texture_prefix
        self._layers_key: tuple | None = None
        self._static_image = QImage()
        self._mask_image = QImage()
        self._handles_image = QImage()
        self._handles_key: tuple | None = None
        self._label_font = QFont()
        self._label_font.setPixelSize(9)
        self._feedback_pressed: dict[int, int] = {}
        self._feedback_expected: dict[int, int] = {}
        self.is_fingering_visible = False
        self._finger_labels = TextAtlas(finger_font(), texture_prefix + ".fingers")
        self._is_live_pedal_down = False
        self._pedal_label = TextAtlas(pedal_badge_font(), texture_prefix + ".pedal")

    def set_fingering_visible(self, is_visible: bool) -> None:
        """Muestra el dedo sugerido sobre las teclas que suenan (COMP-10)."""
        self.is_fingering_visible = is_visible
        self.update()

    def set_style(self, style: str) -> None:
        """"normal" (teclado opaco) u "overlay" (translúcido, para dibujar sobre el teclado del video)."""
        if style not in ("normal", "overlay"):
            raise ValueError(f"Estilo de teclado desconocido: {style}")
        self._style = style
        self.update()

    def set_pedal(self, spans: list[dict] | None) -> None:
        """Tramos de pedal de notes.json ({"start", "end"}); None o vacío oculta el indicador."""
        self._pedal = sorted((float(span["start"]), float(span["end"])) for span in spans or [])
        self.update()

    def set_live_pedal(self, is_down: bool) -> None:
        """Pedal de sostenido del teclado MIDI del usuario: mientras está pisado se ve "Ped." en una esquina."""
        if is_down == self._is_live_pedal_down:
            return
        self._is_live_pedal_down = is_down
        self.update()

    @property
    def is_live_pedal_down(self) -> bool:
        return self._is_live_pedal_down

    def is_pedal_down(self, seconds: float) -> bool:
        return any(start <= seconds < end for start, end in self._pedal)

    def is_alignment_editing(self) -> bool:
        return self._is_editing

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

    def _new_layer(self) -> QImage:
        return new_layer(self.width(), self.height(), self.devicePixelRatioF())

    def _build_static(self) -> QImage:
        """Teclas en reposo; en el estilo overlay no hay (se ven las del video)."""
        palette = self._palette
        image = self._new_layer()
        if self._style == "overlay":
            return image
        image.fill(palette.background)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        geometry = self.key_geometry()
        height = float(self.height())
        top = self._key_top()
        fallboard = QLinearGradient(0, 0, 0, top)
        fallboard.setColorAt(0, palette.fallboard)
        fallboard.setColorAt(1, palette.fallboard_edge)
        painter.fillRect(QRectF(0, 0, self.width(), top), fallboard)
        shade = QLinearGradient(0, top, 0, height)
        shade.setColorAt(0, palette.white_key)
        shade.setColorAt(0.82, palette.white_key)
        shade.setColorAt(1, palette.white_key_shade)
        painter.setFont(self._label_font)
        keys = [(pitch, geometry.key(pitch)) for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1)]
        for pitch, rect in keys:
            if rect.is_black or rect.width <= 0:
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawPath(self._key_path(rect, False))
            if pitch % 12 == 0 and rect.width >= 14:
                painter.setPen(palette.key_label)
                painter.drawText(QRectF(rect.x, height - 15, rect.width, 13), Qt.AlignmentFlag.AlignCenter, pitch_name(pitch))
        face = QLinearGradient(0, top, 0, self._black_bottom())
        face.setColorAt(0, palette.black_key)
        face.setColorAt(0.8, palette.black_key)
        face.setColorAt(1, palette.black_key_top)
        painter.setPen(Qt.PenStyle.NoPen)
        for _pitch, rect in keys:
            if not rect.is_black or rect.width <= 0:
                continue
            painter.setBrush(palette.key_edge)
            painter.drawPath(self._key_path(rect, True, inset=0.0))
            painter.setBrush(face)
            painter.drawPath(self._black_face_path(rect))
        painter.end()
        return image

    def _black_face_path(self, rect: KeyRect) -> QPainterPath:
        """Cara superior de la tecla negra, más angosta que su borde para dar relieve."""
        top = self._key_top()
        bottom = self._black_bottom() - 3.5
        side = min(1.5, rect.width / 6)
        radius = min(2.0, rect.width / 4)
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect.x + side, top - radius, rect.width - 2 * side, bottom - top + radius), radius, radius)
        return path

    def _build_mask(self) -> QImage:
        """Forma iluminable de cada tecla: blancas alternadas en rojo y azul (vecinas en canales distintos, así el
        borde suavizado de una no tiñe a la otra) y caras de las negras en verde. Ninguna forma pisa a otra (entre
        blancas queda 1 px), así que alcanza con pintar encima; a las blancas se les borra la zona que tapan las
        negras, que da la misma cobertura que restar trazos tecla por tecla y cuesta mucho menos."""
        image = self._new_layer()
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        geometry = self.key_geometry()
        keys = [(pitch, geometry.key(pitch)) for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1)
                if geometry.key(pitch).width > 0 and geometry.is_visible(pitch)]
        blacks = [rect for _pitch, rect in keys if rect.is_black]
        for pitch, rect in keys:
            if not rect.is_black:
                painter.setBrush(MASK_COLORS[mask_channel(pitch)])
                painter.drawPath(self._key_path(rect, False))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        painter.setBrush(QColor(0, 0, 0))
        for rect in blacks:
            painter.drawRect(QRectF(rect.x, 0, rect.width, self._black_bottom()))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setBrush(MASK_COLORS[mask_channel(LOWEST_PITCH + 1)])
        for rect in blacks:
            painter.drawPath(self._black_face_path(rect))
        painter.end()
        return image

    def _static_layers(self, renderer) -> None:
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.geometry_version(), self._style,
               theme.revision())
        if self._layers_key != key:
            self._static_image = self._build_static()
            self._mask_image = self._build_mask()
            self._layers_key = key
        renderer.set_image(self._texture_prefix + ".static", self._static_image, key)
        renderer.set_image(self._texture_prefix + ".mask", self._mask_image, key)

    def set_feedback(self, pressed: dict[int, int], expected: dict[int, int]) -> None:
        """Teclas del modo de espera: `pressed` (altura -> FEEDBACK_CORRECT o FEEDBACK_WRONG) son las que toca el
        usuario y `expected` (altura -> mano) las que faltan del acorde, con un pulso. Alturas ya transpuestas."""
        if pressed == self._feedback_pressed and not expected and not self._feedback_expected:
            return
        self._feedback_pressed = dict(pressed)
        self._feedback_expected = dict(expected)
        self.update()

    def _lit_keys(self, now: float) -> dict[int, tuple[int, float]]:
        """Altura -> (mano, intensidad 0 a 1) de las teclas sonando, esperadas o tocadas por el usuario."""
        lit = self._playing_keys(now)
        if self._feedback_expected:
            pulse = 0.6 + 0.35 * math.sin(time.monotonic() * PULSE_RADIANS_PER_SECOND)
            for pitch, hand in self._feedback_expected.items():
                if LOWEST_PITCH <= pitch <= HIGHEST_PITCH:
                    lit[pitch] = (hand, pulse)
        for pitch, code in self._feedback_pressed.items():
            if LOWEST_PITCH <= pitch <= HIGHEST_PITCH:
                lit[pitch] = (code, 1.0)
        return lit

    def _playing_keys(self, now: float) -> dict[int, tuple[int, float]]:
        lit: dict[int, tuple[int, float]] = {}
        if self._index is None or len(self._index) == 0:
            return lit
        visible = self._index.visible(now - RELEASE_SECONDS, now)
        hands = visible_hands(visible)
        for position, (start, end, pitch, velocity) in enumerate(zip(
            visible.starts.tolist(), visible.ends.tolist(), visible.pitches.tolist(), visible.velocities.tolist(), strict=True
        )):
            pitch += self.transpose_semitones
            if start > now or not LOWEST_PITCH <= pitch <= HIGHEST_PITCH:
                continue
            fade = 1.0 if end > now else 1.0 - (now - end) / RELEASE_SECONDS
            intensity = velocity_strength(velocity) * fade
            if intensity > lit.get(pitch, (0, 0.0))[1]:
                lit[pitch] = (hands[position] if hands else HAND_UNKNOWN, intensity)
        return lit

    def _compare_pitches(self, now: float) -> set[int]:
        if self._second_index is None or len(self._second_index) == 0:
            return set()
        shifted = {pitch + self.transpose_semitones for pitch in self._second_index.sounding_pitches(now)}
        return {pitch for pitch in shifted if LOWEST_PITCH <= pitch <= HIGHEST_PITCH}

    def lit_key_gradient(self, pitch: int, hand: int, intensity: float) -> tuple[QColor, QColor, QColor, float]:
        """Degradado vertical de una tecla encendida: colores de arriba, del medio y de abajo, y la posición del
        medio (0 a 1). Mismos colores que el QPainter de antes: cuerpo oscurecido, cuerpo y aclarado."""
        palette = self._palette
        color = palette.hand_color(hand)
        is_black = is_black_key(pitch)
        if self._style == "overlay":
            fill = QColor(color)
            fill.setAlpha(round(80 + 150 * intensity))
            return QColor(255, 255, 255, round(30 * intensity)), fill, fill, 1.0
        base = palette.black_key if is_black else palette.white_key
        body = _mix(base, color, (0.5 + 0.5 * intensity) if is_black else 0.35 + 0.65 * intensity)
        return body.darker(112), body, body.lighter(112), 0.75

    def clear_color(self) -> QColor:
        return QColor(self._palette.background) if self._style == "normal" else QColor(0, 0, 0, 0)

    def paint_scene(self, batch: QuadBatch, renderer) -> None:
        width, height = float(self.width()), float(self.height())
        self._static_layers(renderer)
        if self._style == "normal":
            batch.add_image(self._texture_prefix + ".static", 0.0, 0.0, width, height)
        else:
            # Sobre el video solo una línea muy tenue arriba: las teclas son las del propio video.
            batch.add_rect(0.0, 0.0, width, 1.0, QColor(255, 255, 255, 30))
        now = self.current_time()
        geometry = self.key_geometry()
        lit = self._lit_keys(now)
        ordered = [pitch for pitch in lit if not is_black_key(pitch)] + [pitch for pitch in lit if is_black_key(pitch)]
        ordered = [pitch for pitch in ordered if geometry.is_visible(pitch)]
        if ordered:
            self._add_lit_keys(batch, geometry, ordered, lit, width, height)
        compare = [pitch for pitch in self._compare_pitches(now) if geometry.is_visible(pitch)]
        if compare:
            rects = []
            for pitch in compare:
                rect = geometry.key(pitch)
                bottom = self._black_bottom() - 4 if rect.is_black else height - 1
                rects.append((rect.x + 1.5, bottom - 5, max(1.0, rect.width - 3), 4.0))
            batch.add_shapes(np.array(rects), premultiplied(self._palette.compare))
        self._add_fingers(batch, renderer, geometry, now)
        if self._pedal and self._style == "normal":
            color = QColor(self._palette.pedal) if self.is_pedal_down(now) else QColor(self._palette.pedal_off)
            batch.add_rect(0.0, 0.0, width, 1.0, color)
        if self._is_live_pedal_down and self._style == "normal":
            self._add_live_pedal_label(batch, renderer)
        if self._is_editing:
            self._add_handles(batch, renderer)

    def _add_live_pedal_label(self, batch: QuadBatch, renderer) -> None:
        """Etiqueta "Ped." con el relleno de acento, arriba a la derecha en la franja sobre las teclas."""
        metrics = QFontMetricsF(pedal_badge_font())
        text_width = metrics.horizontalAdvance(PEDAL_BADGE_TEXT)
        badge_width = text_width + 2 * PEDAL_BADGE_PADDING
        left = float(self.width()) - badge_width - PEDAL_BADGE_MARGIN
        top = (KEY_TOP_NORMAL - PEDAL_BADGE_HEIGHT) / 2
        batch.add_rect(left, top, badge_width, PEDAL_BADGE_HEIGHT, QColor(theme.ACCENT), radius=PEDAL_BADGE_HEIGHT / 2)
        baseline = top + (PEDAL_BADGE_HEIGHT + metrics.ascent() - metrics.descent()) / 2
        self._pedal_label.add_text(batch, PEDAL_BADGE_TEXT, left + PEDAL_BADGE_PADDING, baseline,
                                   QColor(theme.ON_ACCENT), self.devicePixelRatioF())
        self._pedal_label.register(renderer)

    def _add_fingers(self, batch: QuadBatch, renderer, geometry: KeyGeometry, now: float) -> None:
        """El dedo sugerido en el borde de abajo de cada tecla que suena."""
        index = self._index
        if not self.is_fingering_visible or index is None or len(index) == 0:
            return
        positions = index.visible_positions(now, now)
        fingers = fingers_at(index, positions)
        if fingers is None:
            return
        ratio = self.devicePixelRatioF()
        height = float(self.height())
        labeled = 0
        for position, finger in zip(positions.tolist(), fingers.tolist(), strict=True):
            pitch = int(index.pitches[position]) + self.transpose_semitones
            if finger == 0 or index.starts[position] > now or not LOWEST_PITCH <= pitch <= HIGHEST_PITCH:
                continue
            if not geometry.is_visible(pitch):
                continue
            rect = geometry.key(pitch)
            if rect.width < MIN_KEY_WIDTH:
                continue
            bottom = self._black_bottom() if rect.is_black else height
            self._finger_labels.add_text(batch, str(finger), rect.x + (rect.width - DIGIT_WIDTH) / 2, bottom - 8,
                                         FINGER_COLOR if rect.is_black else FINGER_KEY_COLOR, ratio)
            labeled += 1
        if labeled:
            self._finger_labels.register(renderer)

    def _add_lit_keys(self, batch: QuadBatch, geometry: KeyGeometry, pitches: list[int],
                      lit: dict[int, tuple[int, float]], width: float, height: float) -> None:
        top = self._key_top()
        black_bottom = self._black_bottom()
        count = len(pitches)
        rects = np.zeros((count, 4))
        gradient = np.zeros((count, 2))
        colors = np.zeros((3, count, 4))
        middle = np.zeros(count)
        channels = np.zeros(count)
        for row, pitch in enumerate(pitches):
            rect = geometry.key(pitch)
            rects[row] = (rect.x, 0.0, rect.width, height)
            gradient[row] = (top, black_bottom if rect.is_black else height)
            hand, intensity = lit[pitch]
            *stops, middle[row] = self.lit_key_gradient(pitch, hand, intensity)
            for stop, color in enumerate(stops):
                colors[stop, row] = premultiplied(color)
            channels[row] = mask_channel(pitch)
        uvs = np.stack([rects[:, 0] / width, rects[:, 1] / height,
                        (rects[:, 0] + rects[:, 2]) / width, (rects[:, 1] + rects[:, 3]) / height], axis=1)
        batch.add_masks(self._texture_prefix + ".mask", rects, uvs, channels, colors[0], colors[1], colors[2],
                        gradient, middle)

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

    def _add_handles(self, batch: QuadBatch, renderer) -> None:
        """Tiradores de alineación: una imagen que se repinta solo cuando se mueven."""
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.geometry_version(), theme.revision())
        if self._handles_key != key:
            self._handles_image = self._new_layer()
            painter = QPainter(self._handles_image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_handles(painter)
            painter.end()
            self._handles_key = key
        name = self._texture_prefix + ".handles"
        renderer.set_image(name, self._handles_image, key)
        batch.add_image(name, 0.0, 0.0, float(self.width()), float(self.height()))

    def _paint_handles(self, painter: QPainter) -> None:
        palette = self._palette
        height = float(self.height())
        for edge in self._handle_positions().values():
            x = min(max(edge, HANDLE_RADIUS), self.width() - HANDLE_RADIUS)
            painter.setPen(QPen(palette.handle, 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, height))
            painter.setPen(QPen(palette.handle_outline, 1))
            painter.setBrush(palette.handle)
            center = QPointF(x, height / 2)
            painter.drawEllipse(center, HANDLE_RADIUS, HANDLE_RADIUS)
            painter.setPen(QPen(palette.handle_grip, 1.5))
            painter.drawLine(QPointF(x - 2, height / 2 - 3), QPointF(x - 2, height / 2 + 3))
            painter.drawLine(QPointF(x + 2, height / 2 - 3), QPointF(x + 2, height / 2 + 3))


MASK_COLORS = (QColor(255, 0, 0), QColor(0, 255, 0), QColor(0, 0, 255))


def _build_mask_channels() -> dict[int, int]:
    channels: dict[int, int] = {}
    whites = 0
    for pitch in range(LOWEST_PITCH, HIGHEST_PITCH + 1):
        if is_black_key(pitch):
            channels[pitch] = 1
        else:
            channels[pitch] = 0 if whites % 2 == 0 else 2
            whites += 1
    return channels


_MASK_CHANNELS = _build_mask_channels()


def mask_channel(pitch: int) -> int:
    """Canal de la máscara de una tecla: negras en el verde; blancas alternadas en rojo y azul."""
    return _MASK_CHANNELS[pitch]


class KeyboardWidget(KeyboardScene, VisualWidget):
    """Teclado en su propio widget QRhi, con clic en las teclas y tiradores para alinearlo con el video."""

    key_clicked = Signal(int)
    alignment_changed = Signal(object)
    alignment_committed = Signal(object)
    alignment_reset = Signal()

    def __init__(self, clock: PlaybackClock | None = None, parent: QWidget | None = None) -> None:
        VisualWidget.__init__(self, clock, parent)
        self._init_keyboard("keyboard")
        self._drag_side: str | None = None
        self._drag_start_x = 0.0
        self._drag_start_edge = 0.0
        self.setMinimumHeight(48)
        self.setMouseTracking(True)
        on_language_change(self, self._apply_alignment_tooltip)

    def sizeHint(self) -> QSize:
        return QSize(880, 96)

    def set_alignment_editing(self, is_editing: bool) -> None:
        self._is_editing = is_editing
        self._drag_side = None
        self._apply_alignment_tooltip()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def _apply_alignment_tooltip(self) -> None:
        self.setToolTip(
            tr("Drag the handles to align the keyboard with the video. Double click a handle to reset.")
            if self._is_editing else ""
        )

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
            self._mode = "full"
            self._invalidate_geometry()
            self.alignment_reset.emit()


class OverlayKeyboard(KeyboardScene, DetachedSurface):
    """Teclado translúcido sobre el teclado del video, dibujado por el propio widget del video en su misma
    pasada (un widget QRhi propio sería opaco o quedaría encima de la barra y los avisos)."""

    def __init__(self, clock: PlaybackClock | None, host: QWidget) -> None:
        self._init_surface(host)
        self._init_visual(clock)
        self._init_keyboard("overlay-keyboard")
        self.set_style("overlay")


class OffscreenKeyboard(KeyboardScene, OffscreenSurface):
    """El teclado fuera de pantalla (motor de visores), con su propio reloj detenido en el tiempo de cada cuadro."""

    def __init__(self) -> None:
        self._init_offscreen()
        self._init_visual(self.offscreen_clock)
        self._init_keyboard("offscreen-keyboard")

    def offscreen_resized(self) -> None:
        self._invalidate_geometry()
