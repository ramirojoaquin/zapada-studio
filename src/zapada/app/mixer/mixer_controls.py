"""Controles dibujados a mano del mezclador: vúmetro estéreo con retención de pico y aviso de saturación, fader vertical
con escala en dB y panorama horizontal. Los usan las tiras de canal, la tira maestra y las cabeceras de los carriles.

Los vúmetros se pintan sin crear objetos por cuadro (colores y rectángulos enteros) y solo se repintan cuando el
nivel mostrado cambia de píxel."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import QFont, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click

FLOOR_DB = -60.0
# El vúmetro cae a esta velocidad (fracción de la escala por segundo) y retiene el pico un rato antes de caer.
FALL_PER_SECOND = 0.7
HOLD_SECONDS = 1.2
CLIP_LEVEL = 0.999
# Los tramos de color del vúmetro: verde hasta -12 dB, acento hasta -3 dB y rojo arriba.
ZONE_EDGES = (0.0, 1.0 - 12.0 / -FLOOR_DB, 1.0 - 3.0 / -FLOOR_DB, 1.0)
ZONE_COLORS = (theme.SUCCESS, theme.ACCENT, theme.DANGER)
FADER_TICKS_DB = (0, -6, -12, -24, -48)
PAN_RANGE = 100


def meter_fraction(amplitude: float) -> float:
    """Posición en la escala del vúmetro (0 a 1) de una amplitud lineal: -60 dB abajo y 0 dB arriba."""
    if amplitude <= 0.001:
        return 0.0
    return max(0.0, min(1.0, 1.0 + 20.0 * math.log10(amplitude) / -FLOOR_DB))


def percent_to_db(percent: float, exponent: int = 1) -> float:
    """dB de un valor 0 a 100: el de una pista es lineal en amplitud (exponent 1) y el maestro es cúbico (3)."""
    if percent <= 0:
        return -math.inf
    return 20.0 * exponent * math.log10(percent / 100.0)


def percent_to_position(percent: float, exponent: int = 1) -> float:
    """Posición del fader (0 abajo, 1 arriba) de un valor: la escala va de -60 dB a 0 dB."""
    if percent <= 0:
        return 0.0
    return max(0.0, min(1.0, 1.0 + percent_to_db(percent, exponent) / -FLOOR_DB))


def position_to_percent(position: float, exponent: int = 1, digits: int = 0) -> float:
    """Valor de una posición del fader. Con `digits` 0 es el porcentaje entero (el maestro); con decimales, la
    resolución fina de las pistas: -inf solo en el tope inferior y sin saltos de 0 a 1 % bajo -40 dB."""
    if position <= 0.0:
        return 0
    decibels = FLOOR_DB * (1.0 - min(position, 1.0))
    percent = max(0.0, min(100.0, round(100.0 * 10.0 ** (decibels / (20.0 * exponent)), digits)))
    return int(percent) if percent.is_integer() else percent


def format_db(percent: float, exponent: int = 1) -> str:
    decibels = percent_to_db(percent, exponent)
    return "-inf" if math.isinf(decibels) else f"{decibels:.1f}"


def pan_text(percent: int) -> str:
    """"L 30", "C" o "R 30": del centro hacia un lado."""
    if percent == 0:
        return translate("Mixer", "C", "pan center")
    if percent < 0:
        return translate("Mixer", "L {value}", "pan left").format(value=-percent)
    return translate("Mixer", "R {value}", "pan right").format(value=percent)


class ChannelMeter(QWidget):
    """Vúmetro vertical estéreo (2 barras) con retención de pico y aviso de saturación; un clic apaga el aviso."""

    def __init__(self, bar_width: int = 5, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar_width = bar_width
        self._shown = [0.0, 0.0]
        self._held = [0.0, 0.0]
        self._held_at = [0.0, 0.0]
        self._last_time = time.monotonic()
        self.is_clipping = False
        self.setFixedWidth(2 * bar_width + 1)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(24)
        bind_call(self, self._refresh_tooltip)
        enable_reset_on_right_click(self, self.clear, lambda: translate("Mixer", "no peak"))

    def _refresh_tooltip(self) -> None:
        tooltip = translate("Mixer", "Level meter, left and right. Click to clear the clip light")
        hint_lines = self.toolTip().split("\n")[1:]
        self.setToolTip("\n".join([tooltip, *hint_lines]))

    def shown(self) -> tuple[float, float]:
        return self._shown[0], self._shown[1]

    def set_levels(self, left: float, right: float) -> None:
        now = time.monotonic()
        fall = FALL_PER_SECOND * min(now - self._last_time, 0.25)
        self._last_time = now
        one_pixel = 1.0 / max(1, self.height())
        is_changed = False
        for channel, level in enumerate((left, right)):
            fraction = meter_fraction(level)
            shown = max(fraction, self._shown[channel] - fall)
            if fraction >= self._held[channel]:
                held = fraction
                self._held_at[channel] = now
            elif now - self._held_at[channel] > HOLD_SECONDS:
                held = max(fraction, self._held[channel] - fall)
            else:
                held = self._held[channel]
            if level >= CLIP_LEVEL and not self.is_clipping:
                self.is_clipping = True
                is_changed = True
            if abs(shown - self._shown[channel]) >= one_pixel or abs(held - self._held[channel]) >= one_pixel:
                is_changed = True
            self._shown[channel] = shown
            self._held[channel] = held
        if is_changed:
            self.update()

    def clear(self) -> None:
        """Apaga el aviso de saturación y la retención del pico."""
        self.is_clipping = False
        self._held = [self._shown[0], self._shown[1]]
        self.update()

    def reset(self) -> None:
        """Sin nivel: parado el reproductor las barras vuelven a cero."""
        self._shown = [0.0, 0.0]
        self._held = [0.0, 0.0]
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clear()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        height = self.height()
        painter.fillRect(0, 0, self.width(), height, theme.SURFACE_PRESSED)
        for channel in (0, 1):
            x = channel * (self._bar_width + 1)
            top = height - int(self._shown[channel] * height)
            for zone, color in enumerate(ZONE_COLORS):
                zone_top = max(top, height - int(ZONE_EDGES[zone + 1] * height))
                zone_bottom = height - int(ZONE_EDGES[zone] * height)
                if zone_bottom > zone_top:
                    painter.fillRect(x, zone_top, self._bar_width, zone_bottom - zone_top, color)
            if self._held[channel] > 0.0:
                painter.fillRect(x, max(0, height - int(self._held[channel] * height) - 1), self._bar_width, 2,
                                 theme.TEXT)
        if self.is_clipping:
            painter.fillRect(0, 0, self.width(), 3, theme.DANGER)
        painter.end()


class ChannelFader(QWidget):
    """Fader vertical con escala en dB. Su valor es el porcentaje de la mezcla (0 a 100): 100 % son 0 dB. Doble clic y
    clic derecho lo devuelven a su valor por omisión."""

    value_changed = Signal(float)

    WIDTH = 48
    HANDLE_HEIGHT = 10
    HANDLE_WIDTH = 16
    GROOVE_X = 34
    TICK_LENGTH = 4
    TICK_GAP = 2

    def __init__(self, exponent: int = 1, default_percent: int = 100, is_master: bool = False,
                 digits: int = 0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.exponent = exponent
        self.digits = digits
        self.default_percent = default_percent
        self._percent = default_percent
        self._is_master = is_master
        self.setFixedWidth(self.WIDTH)
        self.setMinimumHeight(80)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._font = QFont(self.font())
        self._font.setPixelSize(theme.FONT_SIZE_CAPTION - 2)
        bind_call(self, self._refresh_tooltip)
        enable_reset_on_right_click(self, self.reset, lambda: translate("Mixer", "0 dB"))

    def sizeHint(self) -> QSize:
        return QSize(self.WIDTH, 160)

    def value(self) -> float:
        return self._percent

    def set_value(self, percent: float) -> None:
        percent = max(0, min(100, percent if self.digits else int(percent)))
        if percent != self._percent:
            self._percent = percent
            self.update()
        self._refresh_tooltip()

    def reset(self) -> None:
        self._change(self.default_percent)

    def _label_text(self) -> str:
        return translate("Mixer", "Master volume") if self._is_master else translate("Mixer", "Volume")

    def _refresh_tooltip(self) -> None:
        tooltip = translate("Mixer", "{name}: {db} dB ({percent} %)").format(
            name=self._label_text(), db=format_db(self._percent, self.exponent), percent=f"{self._percent:.4g}")
        hint_lines = self.toolTip().split("\n")[1:]
        self.setToolTip("\n".join([tooltip, *hint_lines]))

    def _track_bounds(self) -> tuple[int, int]:
        half = self.HANDLE_HEIGHT // 2
        return half, self.height() - half

    def _y_of(self, percent: float) -> int:
        top, bottom = self._track_bounds()
        return bottom - round(percent_to_position(percent, self.exponent) * (bottom - top))

    def _percent_at(self, y: float) -> float:
        top, bottom = self._track_bounds()
        position = (bottom - y) / max(1, bottom - top)
        return position_to_percent(max(0.0, min(1.0, position)), self.exponent, self.digits)

    def _change(self, percent: float) -> None:
        if percent == self._percent:
            return
        self._percent = percent
        self._refresh_tooltip()
        self.update()
        self.value_changed.emit(percent)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._change(self._percent_at(event.position().y()))
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._change(self._percent_at(event.position().y()))
            return
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset()
            return
        super().mouseDoubleClickEvent(event)

    def tick_left(self) -> int:
        """Las marcas y los números quedan a la izquierda de la manija: a 0 dB la manija no tapa su marca."""
        return self.GROOVE_X - self.HANDLE_WIDTH // 2 - self.TICK_GAP - self.TICK_LENGTH

    def label_right(self) -> int:
        return self.tick_left() - self.TICK_GAP

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setFont(self._font)
        top, bottom = self._track_bounds()
        painter.fillRect(self.GROOVE_X - 1, top, 3, bottom - top, theme.SURFACE_PRESSED)
        painter.setPen(theme.TEXT_FAINT)
        for decibels in FADER_TICKS_DB:
            y = bottom - round((1.0 + decibels / -FLOOR_DB) * (bottom - top))
            painter.fillRect(self.tick_left(), y, self.TICK_LENGTH, 1, theme.TEXT_FAINT)
            painter.drawText(QRect(0, y - 5, self.label_right(), 10),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), str(decibels))
        y = self._y_of(self._percent)
        handle = QRect(self.GROOVE_X - self.HANDLE_WIDTH // 2, y - self.HANDLE_HEIGHT // 2, self.HANDLE_WIDTH,
                       self.HANDLE_HEIGHT)
        painter.fillRect(handle, theme.TEXT_MUTED)
        painter.fillRect(handle.left(), y, handle.width(), 1, theme.SURFACE)
        painter.end()


class PanControl(QWidget):
    """Panorama horizontal de -100 (izquierda) a 100 (derecha); doble clic y clic derecho lo centran."""

    value_changed = Signal(int)

    MARGIN = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._percent = 0
        self.setFixedHeight(14)
        self.setMinimumWidth(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_call(self, self._refresh_tooltip)
        enable_reset_on_right_click(self, self.reset, lambda: translate("Mixer", "center"))

    def value(self) -> int:
        return self._percent

    def set_value(self, percent: int) -> None:
        percent = max(-PAN_RANGE, min(PAN_RANGE, int(percent)))
        if percent != self._percent:
            self._percent = percent
            self.update()
        self._refresh_tooltip()

    def reset(self) -> None:
        self._change(0)

    def _refresh_tooltip(self) -> None:
        tooltip = translate("Mixer", "Pan: {value}").format(value=pan_text(self._percent))
        hint_lines = self.toolTip().split("\n")[1:]
        self.setToolTip("\n".join([tooltip, *hint_lines]))

    def _x_of(self, percent: int) -> float:
        span = self.width() - 2 * self.MARGIN
        return self.MARGIN + (percent + PAN_RANGE) / (2 * PAN_RANGE) * span

    def _percent_at(self, x: float) -> int:
        span = max(1, self.width() - 2 * self.MARGIN)
        return max(-PAN_RANGE, min(PAN_RANGE, round((x - self.MARGIN) / span * 2 * PAN_RANGE - PAN_RANGE)))

    def _change(self, percent: int) -> None:
        if percent == self._percent:
            return
        self._percent = percent
        self._refresh_tooltip()
        self.update()
        self.value_changed.emit(percent)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._change(self._percent_at(event.position().x()))
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._change(self._percent_at(event.position().x()))
            return
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = self.height() / 2
        painter.setPen(QPen(theme.SURFACE_PRESSED, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(self.MARGIN, middle), QPointF(self.width() - self.MARGIN, middle))
        center = self._x_of(0)
        painter.setPen(QPen(theme.TEXT_FAINT, 1))
        painter.drawLine(QPointF(center, middle - 4), QPointF(center, middle + 4))
        if self._percent:
            painter.setPen(QPen(theme.ACCENT, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(center, middle), QPointF(self._x_of(self._percent), middle))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.TEXT if self._percent else theme.TEXT_MUTED)
        painter.drawEllipse(QPointF(self._x_of(self._percent), middle), 4.5, 4.5)
        painter.end()



class EqKnob(QWidget):
    """Una perilla del ecualizador de una pista, horizontal y compacta: la barra muestra el nombre y el valor, y se
    arrastra, se mueve con la rueda y vuelve al valor plano con doble clic o clic derecho.

    Los valores se mueven en pasos de `step`; con `is_logarithmic` el recorrido es logarítmico (frecuencias) y, con
    `has_off`, el extremo izquierdo apaga el control (valor 0)."""

    value_changed = Signal(float)

    BAR_HEIGHT = 16
    OFF_FRACTION = 0.04

    def __init__(self, name: str, minimum: float, maximum: float, default: float, formatter,
                 step: float = 0.5, is_logarithmic: bool = False, has_off: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.band = name
        self._minimum = minimum
        self._maximum = maximum
        self._default = default
        self._format = formatter
        self._step = step
        self._is_logarithmic = is_logarithmic
        self._has_off = has_off
        self._value = default
        self._label = lambda: name
        self.setFixedHeight(self.BAR_HEIGHT)
        self.setMinimumWidth(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_call(self, self._refresh_tooltip)
        enable_reset_on_right_click(self, self.reset, lambda: self._format(self._default))

    def set_label(self, label) -> None:
        """El nombre que se muestra, como función para que siga al idioma."""
        self._label = label
        self._refresh_tooltip()
        self.update()

    def value(self) -> float:
        return self._value

    def set_value(self, value: float) -> None:
        """Pone el valor sin avisar: lo usa quien muestra el estado de la mezcla."""
        value = self._clamp(value)
        if value != self._value:
            self._value = value
            self.update()
        self._refresh_tooltip()

    def reset(self) -> None:
        self._change(self._default)

    def _clamp(self, value: float) -> float:
        if self._has_off and value <= 0:
            return 0.0
        return max(self._minimum, min(self._maximum, value))

    def _fraction_of(self, value: float) -> float:
        if self._has_off and value <= 0:
            return 0.0
        if self._is_logarithmic:
            span = math.log(self._maximum / self._minimum)
            fraction = math.log(max(value, self._minimum) / self._minimum) / span
        else:
            fraction = (value - self._minimum) / (self._maximum - self._minimum)
        if self._has_off:
            return self.OFF_FRACTION + fraction * (1.0 - self.OFF_FRACTION)
        return fraction

    def _value_at(self, fraction: float) -> float:
        fraction = max(0.0, min(1.0, fraction))
        if self._has_off:
            if fraction <= self.OFF_FRACTION / 2:
                return 0.0
            fraction = max(0.0, (fraction - self.OFF_FRACTION) / (1.0 - self.OFF_FRACTION))
        if self._is_logarithmic:
            value = self._minimum * math.exp(fraction * math.log(self._maximum / self._minimum))
        else:
            value = self._minimum + fraction * (self._maximum - self._minimum)
        return float(round(value / self._step) * self._step)

    def _x_of(self, value: float) -> float:
        return self._fraction_of(value) * self.width()

    def _change(self, value: float) -> None:
        value = self._clamp(value)
        if value == self._value:
            return
        self._value = value
        self._refresh_tooltip()
        self.update()
        self.value_changed.emit(value)

    def _refresh_tooltip(self) -> None:
        tooltip = translate("Mixer", "{name}: {value}").format(name=self._label(), value=self._format(self._value))
        hint_lines = self.toolTip().split("\n")[1:]
        self.setToolTip("\n".join([tooltip, *hint_lines]))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._change(self._value_at(event.position().x() / max(1, self.width())))
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._change(self._value_at(event.position().x() / max(1, self.width())))
            return
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        direction = 1 if event.angleDelta().y() > 0 else -1
        if self._is_logarithmic:
            self._change(self._value_at(self._fraction_of(self._value) + direction * 0.05))
        else:
            self._change(self._value + direction * self._step * 2)
        event.accept()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.SURFACE_PRESSED)
        origin = self._x_of(self._default)
        current = self._x_of(self._value)
        if self._value != self._default:
            painter.fillRect(QRect(round(min(origin, current)), 0, max(1, round(abs(current - origin))),
                                   self.height()), theme.ACCENT)
        painter.setPen(theme.TEXT if self._value != self._default else theme.TEXT_MUTED)
        font = QFont(self.font())
        font.setPixelSize(10)
        painter.setFont(font)
        text_area = self.rect().adjusted(3, 0, -3, 0)
        painter.drawText(text_area, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self._label())
        painter.drawText(text_area, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                         self._format(self._value))
        painter.end()


def gain_text(decibels: float) -> str:
    """"+3.0 dB" o "0 dB" para una banda del ecualizador."""
    if not decibels:
        return translate("Mixer", "0 dB")
    return translate("Mixer", "{db:+.1f} dB").format(db=decibels)


def frequency_text(hertz: float) -> str:
    """"800 Hz", "1.5 kHz" o "off" para una frecuencia del ecualizador (0 es apagado)."""
    if hertz <= 0:
        return translate("Mixer", "off")
    if hertz >= 1000:
        return translate("Mixer", "{khz:.1f} kHz").format(khz=hertz / 1000)
    return translate("Mixer", "{hz:.0f} Hz").format(hz=hertz)
