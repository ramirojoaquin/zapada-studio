"""Common panel pieces (work sidebar, mixer, dialogs): button, list, label, legend, section title, row with a switch,
list with an empty state and a panel's margin."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QPushButton, QStackedLayout, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, ToggleSwitch
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_text, bind_tooltip


def make_button(text: Text, tooltip: Text = "", icon_name: str = "", variant: str = "") -> QPushButton:
    button = QPushButton()
    bind_text(button, text)
    bind_tooltip(button, tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        is_primary = variant == "primary"
        color = theme.ON_ACCENT if is_primary else theme.TEXT_MUTED
        button.setIcon(icon(icon_name, color, theme.ON_ACCENT if is_primary else theme.TEXT))
        button.setIconSize(QSize(16, 16))
    if variant:
        button.setProperty("variant", variant)
    return button


def make_list() -> QListWidget:
    list_widget = QListWidget()
    list_widget.setObjectName("PanelList")
    list_widget.setUniformItemSizes(True)
    return list_widget


def make_label(text: Text) -> QLabel:
    label = QLabel()
    bind_text(label, text)
    return label


def make_caption(text: Text, object_name: str = "Muted") -> QLabel:
    label = QLabel()
    bind_text(label, text)
    label.setObjectName(object_name)
    label.setWordWrap(True)
    return label


def set_caption_text(label: QLabel, text: str) -> None:
    """Sets the text of a status label and hides it if it ends up empty, so it does not leave a gap in the panel."""
    label.setText(text)
    label.setVisible(bool(text))


class SwitchRow(QWidget):
    """Row with the label on the left and a `ToggleSwitch` on the right: the only switch style in the panels. A click
    on the label also toggles it."""

    toggled = Signal(bool)

    def __init__(self, text: Text, tooltip: Text = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.switch = ToggleSwitch()
        self.label = make_label(text)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.switch)
        bind_tooltip(self, tooltip)
        self.switch.toggled.connect(self.toggled)

    def isChecked(self) -> bool:
        return self.switch.isChecked()

    def setChecked(self, is_checked: bool) -> None:
        self.switch.setChecked(is_checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.switch.isEnabled():
            self.switch.click()
            return
        super().mousePressEvent(event)


def make_section_title(text: Text, button: IconButton | None = None) -> QWidget:
    """Section title; with an icon `button` on the right in the same row."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(make_caption(text, "SectionTitle"), 1)
    if button is not None:
        layout.addWidget(button)
    return row


class ListWithEmptyState(QWidget):
    """List that, when empty, shows a centered icon and text in its place."""

    def __init__(self, list_widget: QListWidget, icon_name: str, text: Text, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.list_widget = list_widget
        empty = QWidget()
        empty.setObjectName("EmptyState")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setSpacing(theme.SPACE_2)
        empty_layout.addStretch(1)
        icon_label = QLabel()
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(icon(icon_name, theme.TEXT_FAINT).pixmap(QSize(32, 32)))
        self.text_label = make_caption(text)
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(icon_label)
        empty_layout.addWidget(self.text_label)
        empty_layout.addStretch(1)
        self.stack = QStackedLayout(self)
        self.stack.addWidget(list_widget)
        self.stack.addWidget(empty)

    def set_empty(self, is_empty: bool) -> None:
        self.stack.setCurrentIndex(1 if is_empty else 0)


def panel_layout(widget: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_4, theme.SPACE_4)
    layout.setSpacing(theme.SPACE_2)
    return layout
