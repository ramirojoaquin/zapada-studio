"""Controles propios del diseño: botones de icono, play redondo, segmentado, stepper, velocidad con popover,
volumen, indicador de trabajos con contador y etiqueta con elipsis."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QSizePolicy, QSlider, QToolButton, QVBoxLayout,
    QWidget,
)

from piano_lab.app import theme
from piano_lab.app.icons import icon
from piano_lab.app.player import MAX_SPEED_PERCENT, MIN_SPEED_PERCENT, SPEED_STEP_PERCENT

SPEED_PRESETS = (50, 75, 90, 100)


class IconButton(QToolButton):
    """Botón de icono cuadrado sin foco de teclado (Espacio y las flechas quedan para el reproductor)."""

    def __init__(self, icon_name: str = "", tooltip: str = "", is_checkable: bool = False,
                 size: int = theme.ICON_BUTTON_SIZE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(is_checkable)
        self.setIconSize(QSize(theme.ICON_SIZE, theme.ICON_SIZE))
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        if icon_name:
            self.setIcon(icon(icon_name))


class ChipButton(QToolButton):
    """Botón con texto (y opcionalmente icono) con aspecto de chip; checked se pinta en acento."""

    def __init__(self, text: str = "", icon_name: str = "", tooltip: str = "", is_checkable: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("chip", True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(is_checkable)
        self.setText(text)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(theme.ICON_BUTTON_SIZE - 2)
        if icon_name:
            self.setIcon(icon(icon_name, theme.TEXT, theme.TEXT))
            self.setIconSize(QSize(16, 16))
            self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)


class PlayButton(QAbstractButton):
    """Play y pausa redondo en acento, dibujado a mano."""

    DIAMETER = 44

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.is_playing = False
        self.setFixedSize(self.DIAMETER, self.DIAMETER)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def set_playing(self, is_playing: bool) -> None:
        self.is_playing = is_playing
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self.DIAMETER, self.DIAMETER)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.isDown():
            color = theme.ACCENT_PRESSED
        elif self.underMouse():
            color = theme.ACCENT_HOVER
        else:
            color = theme.ACCENT
        bounds = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(bounds)
        painter.setBrush(theme.ON_ACCENT)
        center = bounds.center()
        if self.is_playing:
            bar_width, bar_height = 4.0, 15.0
            for offset in (-4.5, 4.5):
                painter.drawRoundedRect(QRectF(center.x() + offset - bar_width / 2, center.y() - bar_height / 2,
                                               bar_width, bar_height), 1.2, 1.2)
        else:
            path = QPainterPath()
            path.moveTo(center.x() - 4.5, center.y() - 8.5)
            path.lineTo(center.x() + 9, center.y())
            path.lineTo(center.x() - 4.5, center.y() + 8.5)
            path.closeSubpath()
            painter.drawPath(path)
        painter.end()


class SegmentedControl(QFrame):
    """Opciones excluyentes en una cápsula; emite la clave elegida."""

    selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QToolButton] = {}
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(2, 2, 2, 2)
        self._layout.setSpacing(2)
        self._group.buttonClicked.connect(self._on_clicked)

    def add_option(self, key: str, text: str, tooltip: str = "", icon_name: str = "") -> QToolButton:
        button = QToolButton()
        button.setCheckable(True)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setText(text)
        button.setToolTip(tooltip)
        button.setProperty("key", key)
        if icon_name:
            button.setIcon(icon(icon_name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))
            button.setIconSize(QSize(15, 15))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                      else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._group.addButton(button)
        self._layout.addWidget(button)
        self._buttons[key] = button
        if len(self._buttons) == 1:
            button.setChecked(True)
        return button

    def button(self, key: str) -> QToolButton:
        return self._buttons[key]

    def current(self) -> str:
        checked = self._group.checkedButton()
        return "" if checked is None else checked.property("key")

    def set_current(self, key: str) -> None:
        if key in self._buttons:
            self._buttons[key].setChecked(True)

    def _on_clicked(self, button: QToolButton) -> None:
        self.selected.emit(button.property("key"))


class Stepper(QFrame):
    """[-] valor [+]; emite +1 o -1 y quien lo usa decide el valor."""

    step_requested = Signal(int)

    def __init__(self, tooltip_minus: str = "", tooltip_plus: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Stepper")
        self.minus_button = IconButton("ph.minus", tooltip_minus, size=28)
        self.plus_button = IconButton("ph.plus", tooltip_plus, size=28)
        self.value_label = QLabel("0")
        self.value_label.setFont(theme.tabular_font(theme.FONT_SIZE))
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value_label.setMinimumWidth(30)
        self.caption_label = QLabel("")
        self.caption_label.setObjectName("Caption")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)
        layout.addWidget(self.caption_label)
        layout.addWidget(self.minus_button)
        layout.addWidget(self.value_label)
        layout.addWidget(self.plus_button)
        self.minus_button.clicked.connect(lambda: self.step_requested.emit(-1))
        self.plus_button.clicked.connect(lambda: self.step_requested.emit(1))

    def set_caption(self, text: str) -> None:
        self.caption_label.setText(text)
        self.caption_label.setVisible(bool(text))

    def set_value_text(self, text: str, is_default: bool) -> None:
        self.value_label.setText(text)
        color = theme.TEXT_MUTED if is_default else theme.ACCENT
        self.value_label.setStyleSheet(f"color: {color.name()};")


class SpeedPopover(QFrame):
    speed_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title_label = QLabel()
        self.title_label.setObjectName("SectionTitle")
        self.value_label = QLabel("100%")
        self.value_label.setFont(theme.tabular_font(theme.FONT_SIZE_DISPLAY, QFont.Weight.DemiBold))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(MIN_SPEED_PERCENT, MAX_SPEED_PERCENT)
        self.slider.setSingleStep(SPEED_STEP_PERCENT)
        self.slider.setPageStep(SPEED_STEP_PERCENT)
        self.slider.setMinimumWidth(240)
        self.preset_buttons: list[ChipButton] = []
        presets = QHBoxLayout()
        presets.setSpacing(theme.SPACE_1)
        for preset in SPEED_PRESETS:
            button = ChipButton(f"{preset}%", is_checkable=True)
            button.setProperty("percent", preset)
            button.clicked.connect(lambda _checked=False, value=preset: self.speed_requested.emit(value))
            presets.addWidget(button)
            self.preset_buttons.append(button)
        self.reset_button = ChipButton("", "ph.arrow-counter-clockwise")
        self.reset_button.clicked.connect(lambda: self.speed_requested.emit(100))
        self.hint_label = QLabel()
        self.hint_label.setObjectName("Caption")
        header = QHBoxLayout()
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.reset_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_4, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        layout.addLayout(header)
        layout.addWidget(self.value_label)
        layout.addWidget(self.slider)
        layout.addLayout(presets)
        layout.addWidget(self.hint_label)
        self.slider.valueChanged.connect(self._on_slider)
        self.retranslate()

    def retranslate(self) -> None:
        self.title_label.setText(self.tr("Speed"))
        self.reset_button.setText(self.tr("Reset"))
        self.hint_label.setText(self.tr("[ and ] change it by 5%, \\ resets it. Pitch stays the same."))

    def _on_slider(self, value: int) -> None:
        snapped = round(value / SPEED_STEP_PERCENT) * SPEED_STEP_PERCENT
        self.speed_requested.emit(snapped)

    def set_speed(self, percent: int) -> None:
        self.value_label.setText(f"{percent}%")
        self.slider.blockSignals(True)
        self.slider.setValue(percent)
        self.slider.blockSignals(False)
        for button in self.preset_buttons:
            button.setChecked(button.property("percent") == percent)


class SpeedButton(ChipButton):
    """Chip con la velocidad actual; abre un popover con deslizador y valores rápidos."""

    speed_requested = Signal(int)

    def __init__(self, tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__("100%", "ph.gauge", tooltip, parent=parent)
        self.setFont(theme.tabular_font(theme.FONT_SIZE))
        self.setMinimumWidth(86)
        self.popover = SpeedPopover(self)
        self.popover.speed_requested.connect(self.speed_requested)
        self.clicked.connect(self.show_popover)

    def set_speed(self, percent: int) -> None:
        self.setText(f"{percent}%")
        self.setProperty("modified", percent != 100)
        self.setChecked(False)
        self.popover.set_speed(percent)

    def show_popover(self) -> None:
        self.popover.adjustSize()
        anchor = self.mapToGlobal(QPointF(0, 0)).toPoint()
        x = anchor.x() + self.width() // 2 - self.popover.width() // 2
        y = anchor.y() - self.popover.height() - theme.SPACE_2
        self.popover.move(x, y)
        self.popover.show()


class VolumeControl(QWidget):
    volume_changed = Signal(int)
    mute_toggled = Signal(bool)

    def __init__(self, tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mute_button = IconButton("ph.speaker-high", tooltip, is_checkable=True)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(100)
        self.slider.setFixedWidth(88)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.mute_button)
        layout.addWidget(self.slider)
        self.slider.valueChanged.connect(self.volume_changed)
        self.slider.valueChanged.connect(lambda _value: self._refresh_icon())
        self.mute_button.toggled.connect(self.mute_toggled)
        self.mute_button.toggled.connect(lambda _checked: self._refresh_icon())

    def set_muted(self, is_muted: bool) -> None:
        self.mute_button.blockSignals(True)
        self.mute_button.setChecked(is_muted)
        self.mute_button.blockSignals(False)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        if self.mute_button.isChecked() or self.slider.value() == 0:
            name = "ph.speaker-x"
        elif self.slider.value() < 50:
            name = "ph.speaker-low"
        else:
            name = "ph.speaker-high"
        self.mute_button.setIcon(icon(name))
        self.slider.setEnabled(not self.mute_button.isChecked())


class BadgeButton(IconButton):
    """Botón de icono con un contador (trabajos activos) y un punto de estado."""

    def __init__(self, icon_name: str, tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__(icon_name, tooltip, parent=parent)
        self.count = 0
        self.dot_color: QColor | None = None

    def set_count(self, count: int, dot_color: QColor | None = None) -> None:
        self.count = count
        self.dot_color = dot_color
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.count <= 0 and self.dot_color is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.count > 0:
            text = str(self.count) if self.count < 10 else "9+"
            font = theme.tabular_font(10, QFont.Weight.Bold)
            painter.setFont(font)
            width = max(16, QFontMetrics(font).horizontalAdvance(text) + 8)
            badge = QRectF(self.width() - width - 1, 1, width, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.ACCENT)
            painter.drawRoundedRect(badge, 8, 8)
            painter.setPen(theme.ON_ACCENT)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.dot_color)
            painter.drawEllipse(QRectF(self.width() - 11, 5, 7, 7))
        painter.end()


class ElidedLabel(QLabel):
    """Etiqueta de una línea que recorta con elipsis en vez de empujar el layout."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        elided = QFontMetrics(self.font()).elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        painter.end()
