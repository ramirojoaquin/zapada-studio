"""Controles propios del diseño: botones de icono, chips, combos que no se recortan, play redondo, segmentado,
stepper, velocidad en línea, volumen, indicador de trabajos con contador, etiqueta con elipsis e interruptor."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyleOptionToolButton,
    QToolButton,
    QToolTip,
    QWidget,
)

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_with_keys
from zapada.app.ui import theme
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text, bind_tooltip, resolve_text, translate
from zapada.app.ui.style_sheet import repolish
from zapada.audio.playback_limits import (
    DEFAULT_SPEED_PERCENT,
    DEFAULT_VOLUME_PERCENT,
    MAX_SPEED_PERCENT,
    MIN_SPEED_PERCENT,
    SPEED_STEP_PERCENT,
)

SPEED_SLIDER_WIDTH = 120
SPEED_SLIDER_COMPACT_WIDTH = 72


def set_text(label: QLabel, text: str) -> None:
    """Sets the text only when it changes (a label refreshed on every tick does not relayout for nothing)."""
    if label.text() != text:
        label.setText(text)


def set_property(widget: QWidget, name: str, value) -> None:
    """Changes a property the style sheet uses and reapplies the style only if it changed."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    repolish(widget)


def small_button(text: Text, icon_name: str = "", variant: str = "") -> QPushButton:
    button = QPushButton()
    bind_text(button, text)
    button.setProperty("size", "small")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if variant:
        button.setProperty("variant", variant)
    if icon_name:
        is_primary = variant == "primary"
        button.setIcon(icon(icon_name, theme.ON_ACCENT if is_primary else theme.TEXT_MUTED,
                            theme.ON_ACCENT if is_primary else theme.TEXT))
        button.setIconSize(QSize(14, 14))
    return button


class IconButton(QToolButton):
    """Botón de icono cuadrado sin foco de teclado (Espacio y las flechas quedan para el reproductor)."""

    def __init__(self, icon_name: str = "", tooltip: Text = "", is_checkable: bool = False,
                 size: int = theme.ICON_BUTTON_SIZE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(is_checkable)
        self.setIconSize(QSize(theme.ICON_SIZE, theme.ICON_SIZE))
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_tooltip(self, tooltip)
        if icon_name:
            self.setIcon(icon(icon_name))


class PanelCloseButton(IconButton):
    """X para ocultar el panel donde está: va arriba a la derecha de cada panel y hace lo mismo que su botón del
    encabezado. El tooltip lleva el atajo de esa acción."""

    SIZE = 28

    def __init__(self, label: Text, action_id: str, size: int = SIZE, parent: QWidget | None = None) -> None:
        spec = SHORTCUTS_BY_ID[action_id]

        def build_tooltip() -> str:
            return tooltip_with_keys(resolve_text(label), spec)

        super().__init__("ph.x", build_tooltip, size=size, parent=parent)
        self.setObjectName("PanelCloseButton")


class RestorePartButton(QToolButton):
    """Franja chica y discreta en el borde donde estaba una parte del escenario que se cerró con su X: un clic la
    vuelve a mostrar. El tooltip lleva el atajo de esa acción."""

    HEIGHT = 26

    def __init__(self, label: Text, action_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        spec = SHORTCUTS_BY_ID[action_id]
        self.setObjectName("RestorePartButton")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setIcon(icon(spec.icon, theme.TEXT_MUTED))
        self.setIconSize(QSize(16, 16))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        def build_tooltip() -> str:
            return tooltip_with_keys(resolve_text(label), spec)

        bind_text(self, label)
        bind_tooltip(self, build_tooltip)
        self.setVisible(False)


class PanelTitleBar(QFrame):
    """Barra de título de un panel que no la trae hecha (el dock de trabajos): título a la izquierda y la X a la
    derecha."""

    def __init__(self, title: Text, close_button: PanelCloseButton, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PanelTitleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.close_button = close_button
        label = QLabel()
        bind_text(label, title)
        label.setObjectName("Muted")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_2, theme.SPACE_1)
        layout.addWidget(label, 1)
        layout.addWidget(close_button)


class CompactToolButton(QToolButton):
    """Botón de herramienta que en una barra compacta puede mostrar solo su ícono: el texto que deja de verse pasa
    a la primera línea de su tooltip."""

    _full_style: Qt.ToolButtonStyle | None = None

    def set_icon_only(self, is_icon_only: bool) -> None:
        """Solo el ícono, o vuelve a como estaba; un botón sin ícono conserva su texto."""
        if is_icon_only and not self.icon().isNull() and self._full_style is None:
            self._full_style = self.toolButtonStyle()
            self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        elif not is_icon_only and self._full_style is not None:
            self.setToolButtonStyle(self._full_style)
            self._full_style = None

    def is_icon_only(self) -> bool:
        return self._full_style is not None

    def sizeHint(self) -> QSize:
        """QToolButton reserves the width of 2 spaces around its text on top of the style sheet padding, so every chip
        and segment came out wider than its padding says (in the transport, that slack alone pushed a Full HD screen
        into a compact level). Without it the text keeps exactly the padding of the style sheet."""
        hint = super().sizeHint()
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        if option.text and option.toolButtonStyle != Qt.ToolButtonStyle.ToolButtonIconOnly:
            hint.setWidth(hint.width() - 2 * self.fontMetrics().horizontalAdvance(" "))
        return hint

    def shown_tooltip(self) -> str:
        """El tooltip que ve la persona: con el texto del botón arriba cuando solo se ve el ícono."""
        if self.is_icon_only() and self.text():
            return "\n".join(text for text in (self.text(), self.toolTip()) if text)
        return self.toolTip()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and self.is_icon_only():
            QToolTip.showText(event.globalPos(), self.shown_tooltip(), self)
            return True
        return super().event(event)


class FittedComboBox(QComboBox):
    """Combo tan ancho como su opción más larga que nunca se angosta: la opción elegida se lee entera siempre (en una
    barra que no entra, la barra se compacta o manda el combo al menú Más). Sin foco de teclado, como los botones."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)

    def minimumSizeHint(self) -> QSize:
        # El mínimo de QComboBox no se recalcula al cambiar la fuente (el tema la cambia al pulir el widget) y queda
        # más angosto que el texto: el mínimo es el tamaño que pide.
        return self.sizeHint()


class ChipButton(CompactToolButton):
    """Botón con texto (y opcionalmente icono) con aspecto de chip; checked se pinta en acento."""

    def __init__(self, text: Text = "", icon_name: str = "", tooltip: Text = "", is_checkable: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("chip", True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(is_checkable)
        bind_text(self, text)
        bind_tooltip(self, tooltip)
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
        self._menu_actions: dict[str, QAction] = {}
        self.dropdown = CompactToolButton()
        self.dropdown.setCheckable(True)
        self.dropdown.setChecked(True)
        self.dropdown.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dropdown.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dropdown.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.dropdown_menu = QMenu(self.dropdown)
        self.dropdown.setMenu(self.dropdown_menu)
        self.dropdown.hide()
        self._layout.addWidget(self.dropdown)
        bind_call(self, self._refresh_dropdown)

    def add_option(self, key: str, text: Text, tooltip: Text = "", icon_name: str = "") -> QToolButton:
        button = CompactToolButton()
        button.setCheckable(True)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_text(button, text)
        bind_tooltip(button, tooltip)
        button.setProperty("key", key)
        if icon_name:
            button.setIcon(icon(icon_name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))
            button.setIconSize(QSize(15, 15))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                      else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._group.addButton(button)
        self._layout.insertWidget(self._layout.count() - 1, button)
        self._buttons[key] = button
        action = QAction(self.dropdown_menu)
        bind_text(action, text)
        action.setCheckable(True)
        action.triggered.connect(lambda _checked=False, key=key: self.choose(key))
        self.dropdown_menu.addAction(action)
        self._menu_actions[key] = action
        if len(self._buttons) == 1:
            button.setChecked(True)
        self._refresh_dropdown()
        return button

    def set_dropdown(self, is_dropdown: bool) -> None:
        """En una barra angosta las opciones pasan a un solo botón con la opción actual y un menú con las demás."""
        for button in self._buttons.values():
            button.setVisible(not is_dropdown)
        self.dropdown.setVisible(is_dropdown)
        self._refresh_dropdown()

    def _refresh_dropdown(self) -> None:
        checked = self._group.checkedButton()
        self.dropdown.setText(f"{checked.text()} \u25be" if checked is not None else "")
        self.dropdown.setToolTip(checked.toolTip() if checked is not None else "")
        for key, action in self._menu_actions.items():
            action.setChecked(checked is not None and checked.property("key") == key)

    def button(self, key: str) -> QToolButton:
        return self._buttons[key]

    def set_icon_only(self, is_icon_only: bool) -> None:
        """En una barra compacta, las opciones con ícono muestran solo el ícono (el texto pasa al tooltip)."""
        for button in self._buttons.values():
            button.set_icon_only(is_icon_only)

    def current(self) -> str:
        checked = self._group.checkedButton()
        return "" if checked is None else checked.property("key")

    def set_current(self, key: str) -> None:
        if key in self._buttons:
            self._buttons[key].setChecked(True)
            self._refresh_dropdown()

    def clear_selection(self) -> None:
        """Ninguna opción marcada (el estado ya no coincide con ninguna)."""
        checked = self._group.checkedButton()
        if checked is not None:
            self._group.setExclusive(False)
            checked.setChecked(False)
            self._group.setExclusive(True)
            self._refresh_dropdown()

    def choose(self, key: str) -> None:
        """Elige la opción como si el usuario la hubiera pulsado: marca el botón y emite selected."""
        self.set_current(key)
        self.selected.emit(key)

    def _on_clicked(self, button: QToolButton) -> None:
        self._refresh_dropdown()
        self.selected.emit(button.property("key"))


class Stepper(QFrame):
    """[-] valor [+]; emite +1 o -1 y quien lo usa decide el valor."""

    step_requested = Signal(int)

    def __init__(self, tooltip_minus: Text = "", tooltip_plus: Text = "", parent: QWidget | None = None) -> None:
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

    def set_caption(self, text: Text) -> None:
        bind_text(self.caption_label, text)

    def set_value_text(self, text: str, is_default: bool) -> None:
        self.value_label.setText(text)
        self.value_label.setProperty("changed", not is_default)
        repolish(self.value_label)


class SpeedControl(QFrame):
    """Velocidad siempre visible: [-] deslizador valor [+]; clic en el valor vuelve a 100 %."""

    speed_requested = Signal(int)

    def __init__(self, tooltip: Text = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Stepper")
        self.locked_tooltip: Text = ""
        self.is_locked = False
        # Las partes del control con su tooltip; el propio control no va en la lista (se mencionaría a sí mismo).
        self._tooltip = tooltip
        self._tooltips: list[tuple[QWidget, Text]] = []
        bind_call(self, lambda: self._show_tooltip(self, self._tooltip))
        self.icon_label = QLabel()
        self.icon_label.setPixmap(icon("ph.gauge", theme.TEXT_MUTED).pixmap(16, 16))
        self.minus_button = IconButton("ph.minus", size=28)
        self.plus_button = IconButton("ph.plus", size=28)
        self._bind_tooltip(self.minus_button, tooltip)
        self._bind_tooltip(self.plus_button, tooltip)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(MIN_SPEED_PERCENT, MAX_SPEED_PERCENT)
        self.slider.setSingleStep(SPEED_STEP_PERCENT)
        self.slider.setPageStep(SPEED_STEP_PERCENT)
        self.slider.setValue(DEFAULT_SPEED_PERCENT)
        self.slider.setFixedWidth(SPEED_SLIDER_WIDTH)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._bind_tooltip(self.slider, tooltip)
        self.value_button = QToolButton()
        self.value_button.setObjectName("SpeedValue")
        self.value_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.value_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.value_button.setFont(theme.tabular_font(theme.FONT_SIZE))
        self.value_button.setFixedWidth(52)
        self.value_button.setText(f"{DEFAULT_SPEED_PERCENT}%")
        self._bind_tooltip(self.value_button,
                           lambda: tooltip_with_keys(translate("SpeedControl", "Back to 100%"),
                                                     SHORTCUTS_BY_ID["speed_reset"]))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 4, 2)
        layout.setSpacing(2)
        layout.addWidget(self.icon_label)
        layout.addWidget(self.minus_button)
        layout.addWidget(self.slider)
        layout.addWidget(self.value_button)
        layout.addWidget(self.plus_button)
        self.minus_button.clicked.connect(lambda: self.speed_requested.emit(self.speed() - SPEED_STEP_PERCENT))
        self.plus_button.clicked.connect(lambda: self.speed_requested.emit(self.speed() + SPEED_STEP_PERCENT))
        self.value_button.clicked.connect(lambda: self.speed_requested.emit(DEFAULT_SPEED_PERCENT))
        self.slider.valueChanged.connect(self._on_slider)

    def _bind_tooltip(self, widget: QWidget, tooltip: Text) -> None:
        """Tooltip de una parte del control; con la velocidad bloqueada todas dicen quién la gobierna."""
        self._tooltips.append((widget, tooltip))
        bind_call(widget, lambda: self._show_tooltip(widget, tooltip))

    def _show_tooltip(self, widget: QWidget, tooltip: Text) -> None:
        widget.setToolTip(resolve_text(self.locked_tooltip if self.is_locked else tooltip))

    def set_locked(self, is_locked: bool, tooltip: Text = "") -> None:
        """Bloquea la velocidad: sigue mostrándose pero no se puede mover; el tooltip dice quién la gobierna."""
        self.is_locked = is_locked
        self.locked_tooltip = tooltip
        self.setEnabled(not is_locked)
        self._show_tooltip(self, self._tooltip)
        for widget, text in self._tooltips:
            self._show_tooltip(widget, text)

    def speed(self) -> int:
        return self.slider.value()

    def _on_slider(self, value: int) -> None:
        snapped = round(value / SPEED_STEP_PERCENT) * SPEED_STEP_PERCENT
        if snapped != value:
            self.slider.blockSignals(True)
            self.slider.setValue(snapped)
            self.slider.blockSignals(False)
        self.speed_requested.emit(snapped)

    def set_speed(self, percent: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(percent)
        self.slider.blockSignals(False)
        self.value_button.setText(f"{percent}%")
        is_default = percent == DEFAULT_SPEED_PERCENT
        self.value_button.setProperty("changed", not is_default)
        repolish(self.value_button)
        self.minus_button.setEnabled(percent > MIN_SPEED_PERCENT)
        self.plus_button.setEnabled(percent < MAX_SPEED_PERCENT)

    def set_density(self, density: int) -> None:
        """0 completo; 1 deslizador corto y sin ícono; 2 solo [-] valor [+] para barras muy angostas."""
        self.slider.setFixedWidth(SPEED_SLIDER_COMPACT_WIDTH if density >= 1 else SPEED_SLIDER_WIDTH)
        self.slider.setVisible(density < 2)
        self.icon_label.setVisible(density < 1)


class VolumeControl(QWidget):
    volume_changed = Signal(int)
    mute_toggled = Signal(bool)

    def __init__(self, tooltip: Text = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mute_button = IconButton("ph.speaker-high", tooltip, is_checkable=True)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(DEFAULT_VOLUME_PERCENT)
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
    """Botón de icono con un contador (trabajos activos), un punto de estado y, opcionalmente, un anillo de
    progreso alrededor del icono. El anillo se repinta solo cuando su arco cambia de grado: nunca se anima solo,
    para no forzar cuadros de la ventana entera (docs/app.md, Rendimiento)."""

    RING_STEPS = 360

    def __init__(self, icon_name: str, tooltip: Text = "", parent: QWidget | None = None) -> None:
        super().__init__(icon_name, tooltip, parent=parent)
        self.count = 0
        self.dot_color: QColor | None = None
        self.ring_step: int | None = None

    def set_count(self, count: int, dot_color: QColor | None = None) -> None:
        if (count, dot_color) == (self.count, self.dot_color):
            return
        self.count = count
        self.dot_color = dot_color
        self.update()

    def set_progress(self, fraction: float | None) -> None:
        """fraction None saca el anillo; 0 deja solo la pista."""
        step = None if fraction is None else round(max(0.0, min(1.0, fraction)) * self.RING_STEPS)
        if step == self.ring_step:
            return
        self.ring_step = step
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.count <= 0 and self.dot_color is None and self.ring_step is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.ring_step is not None:
            side = min(self.width(), self.height()) - 6
            ring = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(theme.with_alpha(theme.ACCENT, 50), 2))
            painter.drawEllipse(ring)
            if self.ring_step > 0:
                painter.setPen(QPen(theme.ACCENT, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawArc(ring, 90 * 16, int(-self.ring_step / self.RING_STEPS * 360 * 16))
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
        elif self.dot_color is not None:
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
