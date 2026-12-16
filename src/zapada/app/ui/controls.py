"""Custom controls of the design: icon buttons, chips, combos that do not clip, round play, segmented, stepper,
inline speed, volume, job indicator with counter, elided label and switch."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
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
    QStyle,
    QStyleOptionButton,
    QStyleOptionComboBox,
    QStyleOptionToolButton,
    QStylePainter,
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
    """Square icon button without keyboard focus (Space and the arrows are left for the player)."""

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
    """X to hide the panel it is in: it sits at the top right of each panel and does the same as its header button.
    The tooltip carries that action's shortcut."""

    SIZE = 28

    def __init__(self, label: Text, action_id: str, size: int = SIZE, parent: QWidget | None = None) -> None:
        spec = SHORTCUTS_BY_ID[action_id]

        def build_tooltip() -> str:
            return tooltip_with_keys(resolve_text(label), spec)

        super().__init__("ph.x", build_tooltip, size=size, parent=parent)
        self.setObjectName("PanelCloseButton")


class RestorePartButton(QToolButton):
    """Small, discreet strip at the edge where a stage part that was closed with its X used to be: a click shows it
    again. The tooltip carries that action's shortcut."""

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
    """Title bar of a panel that does not come with one (the jobs dock): title on the left and the X on the right."""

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
    """Tool button that in a compact bar can show only its icon: the text that is no longer visible moves to the
    first line of its tooltip."""

    _full_style: Qt.ToolButtonStyle | None = None

    def set_icon_only(self, is_icon_only: bool) -> None:
        """Icon only, or back to how it was; a button without an icon keeps its text."""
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
        """The tooltip the user sees: with the button text on top when only the icon is visible."""
        if self.is_icon_only() and self.text():
            return "\n".join(text for text in (self.text(), self.toolTip()) if text)
        return self.toolTip()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and self.is_icon_only():
            QToolTip.showText(event.globalPos(), self.shown_tooltip(), self)
            return True
        return super().event(event)


class FittedComboBox(QComboBox):
    """Combo as wide as its longest option that never narrows: the chosen option is always read in full (in a bar
    that does not fit, the bar compacts or sends the combo to the More menu). Without keyboard focus, like the
    buttons."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)

    def sizeHint(self) -> QSize:
        # QComboBox measures its options by their ink box (QFontMetrics.boundingRect), which in some fonts is a pixel
        # narrower than the advance the text is drawn with, and the last letter is clipped: the difference is added.
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        drawn, measured = 0, 0
        for index in range(self.count()):
            text = self.itemText(index)
            icon_width = 0 if self.itemIcon(index).isNull() else self.iconSize().width() + 4
            drawn = max(drawn, metrics.horizontalAdvance(text) + icon_width)
            measured = max(measured, metrics.boundingRect(text).width() + icon_width)
        return QSize(hint.width() + max(0, drawn - measured), hint.height())

    def minimumSizeHint(self) -> QSize:
        # The QComboBox minimum is not recomputed when the font changes (the theme changes it when polishing the widget)
        # and ends up narrower than the text: the minimum is the size it asks for.
        return self.sizeHint()


class ShrinkableComboBox(FittedComboBox):
    """Fitted combo that may give width back: it asks for its longest option but, while `is_shrinkable`, a bar can
    squeeze it down to `SHRUNK_WIDTH`, and the chosen text is elided (the full option is in the list). The list stays
    inside `popup_bounds()` (a rectangle in screen coordinates, when set): it scrolls inside when it is taller. The
    style of the app opens the list over the combo and ignores `maxVisibleItems`, so the opened list is resized."""

    SHRUNK_WIDTH = 110

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.popup_bounds: Callable[[], QRect] | None = None
        self.is_shrinkable = True

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        return QSize(min(hint.width(), self.SHRUNK_WIDTH) if self.is_shrinkable else hint.width(), hint.height())

    def paintEvent(self, _event) -> None:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                            QStyle.SubControl.SC_ComboBoxArrow, self)
        edit = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, self)
        icon_width = 0 if option.currentIcon.isNull() else option.iconSize.width() + 4
        available = min(edit.width(), arrow.left() - edit.left()) - icon_width
        option.currentText = self.fontMetrics().elidedText(
            option.currentText, Qt.TextElideMode.ElideRight, max(0, available))
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)

    def showPopup(self) -> None:
        super().showPopup()
        if self.popup_bounds is None:
            return
        container = self.view().window()
        bounds = self.popup_bounds()
        height = min(container.height(), bounds.height())
        top = min(max(container.y(), bounds.top()), bounds.bottom() + 1 - height)
        container.setGeometry(container.x(), top, container.width(), height)
        self.view().scrollTo(self.view().currentIndex())


class ChipButton(CompactToolButton):
    """Button with text (and optionally an icon) styled as a chip; checked is painted in the accent color."""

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
    """Round play and pause in the accent color, drawn by hand."""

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
    """Mutually exclusive options in a capsule; emits the chosen key."""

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
        self._unselected_text: Text = ""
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
        """In a narrow bar the options become a single button with the current option and a menu with the rest."""
        for button in self._buttons.values():
            button.setVisible(not is_dropdown)
        self.dropdown.setVisible(is_dropdown)
        self._refresh_dropdown()

    def set_unselected_text(self, text: Text) -> None:
        """What the drop-down says while no option is checked (the state no longer matches any)."""
        self._unselected_text = text
        self._refresh_dropdown()

    def _refresh_dropdown(self) -> None:
        checked = self._group.checkedButton()
        if checked is not None:
            self.dropdown.setText(f"{checked.text()} \u25be")
            self.dropdown.setToolTip(checked.toolTip())
        else:
            unselected = resolve_text(self._unselected_text)
            self.dropdown.setText(f"{unselected} \u25be" if unselected else "")
            self.dropdown.setToolTip(unselected)
        for key, action in self._menu_actions.items():
            action.setChecked(checked is not None and checked.property("key") == key)

    def button(self, key: str) -> QToolButton:
        return self._buttons[key]

    def set_icon_only(self, is_icon_only: bool) -> None:
        """In a compact bar, options with an icon show only the icon (the text moves to the tooltip)."""
        for button in self._buttons.values():
            button.set_icon_only(is_icon_only)

    def options_width(self) -> int:
        """The width the options need side by side (what the capsule asks for when it is not a drop-down)."""
        margins = self._layout.contentsMargins()
        return (sum(button.sizeHint().width() + self._layout.spacing() for button in self._buttons.values())
                + margins.left() + margins.right())

    def current(self) -> str:
        checked = self._group.checkedButton()
        return "" if checked is None else checked.property("key")

    def set_current(self, key: str) -> None:
        if key in self._buttons:
            self._buttons[key].setChecked(True)
            self._refresh_dropdown()

    def clear_selection(self) -> None:
        """No option checked (the state no longer matches any)."""
        checked = self._group.checkedButton()
        if checked is not None:
            self._group.setExclusive(False)
            checked.setChecked(False)
            self._group.setExclusive(True)
            self._refresh_dropdown()

    def choose(self, key: str) -> None:
        """Picks the option as if the user had pressed it: checks the button and emits selected."""
        self.set_current(key)
        self.selected.emit(key)

    def _on_clicked(self, button: QToolButton) -> None:
        self._refresh_dropdown()
        self.selected.emit(button.property("key"))


class Stepper(QFrame):
    """[-] value [+]; emits +1 or -1 and the caller decides the value."""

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
    """Always-visible speed: [-] slider value [+]; a click on the value goes back to 100 %."""

    speed_requested = Signal(int)

    def __init__(self, tooltip: Text = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Stepper")
        self.locked_tooltip: Text = ""
        self.is_locked = False
        # The parts of the control with their tooltip; the control itself is not in the list (it would mention itself).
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
        """Tooltip of a part of the control; with the speed locked, all of them say who governs it."""
        self._tooltips.append((widget, tooltip))
        bind_call(widget, lambda: self._show_tooltip(widget, tooltip))

    def _show_tooltip(self, widget: QWidget, tooltip: Text) -> None:
        widget.setToolTip(resolve_text(self.locked_tooltip if self.is_locked else tooltip))

    def set_locked(self, is_locked: bool, tooltip: Text = "") -> None:
        """Locks the speed: it is still shown but cannot be moved; the tooltip says who governs it."""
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
        """0 full; 1 short slider without icon; 2 only [-] value [+] for very narrow bars."""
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
    """Icon button with a counter (active jobs), a status dot and, optionally, a progress ring around the icon. The
    ring is repainted only when its arc changes by a degree: it never animates on its own, so as not to force
    frames of the whole window (docs/app.md, Performance)."""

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
        """fraction None removes the ring; 0 leaves only the track."""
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
    """Single-line label that elides with an ellipsis instead of pushing the layout."""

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


class ElidedButton(QPushButton):
    """Push button that asks for its full text but can shrink below it: the text is elided with an ellipsis
    instead of forcing the width of the panel it lives in."""

    ELLIPSIS_MINIMUM_CHARACTERS = 2

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        # Preferred (not the Minimum of a push button) lets a layout shrink it down to minimumSizeHint.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        text_width = metrics.horizontalAdvance(self.text())
        shortest = self.ELLIPSIS_MINIMUM_CHARACTERS * metrics.horizontalAdvance("\u2026")
        return QSize(hint.width() - max(0, text_width - shortest), hint.height())

    def paintEvent(self, _event) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        contents = self.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)
        icon_width = 0 if option.icon.isNull() else option.iconSize.width() + 4
        option.text = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(0, contents.width() - icon_width))
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)


class ToggleSwitch(QAbstractButton):
    """Rounded switch: gray when off, accent color when on."""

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
