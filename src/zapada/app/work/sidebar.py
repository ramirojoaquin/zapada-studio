"""Collapsible sidebar: a rail of icons (Tracks, Loops, Markers, Annotations, Practice, Audio, then Work and Export) and
the chosen panel."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, PanelCloseButton
from zapada.app.ui.current_page_stack import CurrentPageStack
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, on_language_change


class _SidebarStack(CurrentPageStack):
    """The width hint is that of the widest page, so the sidebar keeps one width when the page changes."""

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        widest = max((self.widget(index).sizeHint().width() for index in range(self.count())), default=0)
        return QSize(max(hint.width(), widest), hint.height())


class Sidebar(QWidget):
    """The rail of section icons and the panel of the chosen section; collapsed, only the rail stays."""

    collapsed_changed = Signal(bool)
    page_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._buttons: dict[str, IconButton] = {}
        self._pages: dict[str, QWidget] = {}
        self._titles: dict[str, Text] = {}
        self._unavailable: set[str] = set()
        self._current = ""
        self._is_collapsed = False
        self.rail = QFrame()
        self.rail.setObjectName("ActivityRail")
        self.rail.setFixedWidth(theme.RAIL_WIDTH)
        self._rail_layout = QVBoxLayout(self.rail)
        self._rail_layout.setContentsMargins(theme.SPACE_2, theme.SPACE_3, theme.SPACE_2, theme.SPACE_3)
        self._rail_layout.setSpacing(theme.SPACE_2)
        self._rail_layout.addStretch(1)
        self.content = QFrame()
        self.content.setObjectName("SidebarContent")
        self.content.setMaximumWidth(theme.SIDEBAR_WIDTH)
        self.content.setMinimumWidth(0)
        self.title_label = QLabel()
        self.title_label.setObjectName("PanelTitle")
        self.close_button = PanelCloseButton(lambda: self.tr("Hide the sidebar"), "toggle_sidebar")
        self.close_button.clicked.connect(lambda: self.set_collapsed(True))
        title_row = QHBoxLayout()
        title_row.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_2, 0)
        title_row.addWidget(self.title_label, 1)
        title_row.addWidget(self.close_button)
        self.stack = _SidebarStack()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(theme.SPACE_2)
        content_layout.addLayout(title_row)
        content_layout.addWidget(self.stack, 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.content)
        layout.addWidget(self.rail)
        self._animation = QPropertyAnimation(self.content, b"maximumWidth", self)
        self._animation.setDuration(theme.DURATION_SLOW)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self._on_animation_finished)
        on_language_change(self, self._refresh_title)

    def add_page(self, key: str, icon_name: str, title: Text, page: QWidget, tooltip: Text = "") -> None:
        button = IconButton(icon_name, tooltip or title, is_checkable=True)
        button.setIcon(icon(icon_name, theme.TEXT_MUTED, theme.TEXT, theme.ACCENT_TEXT))
        button.setProperty("rail", True)
        button.clicked.connect(lambda _checked=False, name=key: self._on_rail_clicked(name))
        self._rail_layout.insertWidget(self._rail_layout.count() - 1, button)
        self._buttons[key] = button
        self._pages[key] = page
        self._titles[key] = title
        self.stack.addWidget(page)
        if not self._current:
            self._select(key)

    def add_separator(self) -> None:
        """A thin line in the rail between 2 groups of sections."""
        line = QFrame()
        line.setObjectName("RailSeparator")
        line.setFixedHeight(1)
        self._rail_layout.insertWidget(self._rail_layout.count() - 1, line)

    def pages(self) -> tuple[str, ...]:
        return tuple(self._pages)

    def is_page_available(self, key: str) -> bool:
        return key in self._pages and key not in self._unavailable

    def set_page_available(self, key: str, is_available: bool) -> None:
        """Hides from the rail a section the work does not have (Tracks in a work of a single track). If it was the open
        section, the first one left opens."""
        if is_available:
            self._unavailable.discard(key)
        else:
            self._unavailable.add(key)
        self._buttons[key].setVisible(is_available)
        if not is_available and key == self._current:
            following = next((name for name in self._pages if self.is_page_available(name)), None)
            if following is not None:
                self._select(following)

    def current_page(self) -> str:
        return self._current

    def is_collapsed(self) -> bool:
        return self._is_collapsed

    def show_page(self, key: str) -> None:
        if self.is_page_available(key):
            self._select(key)
            self.set_collapsed(False)

    def toggle_page(self, key: str) -> None:
        """Opens the section or, if it is already open, collapses the bar (the shortcut of a section opens and closes
        it)."""
        self._on_rail_clicked(key)

    def toggle(self) -> None:
        self.set_collapsed(not self._is_collapsed)

    def set_collapsed(self, is_collapsed: bool, is_animated: bool = True) -> None:
        if is_collapsed == self._is_collapsed and self._animation.state() != QPropertyAnimation.State.Running:
            self._sync_buttons()
            return
        self._is_collapsed = is_collapsed
        self._sync_buttons()
        target = 0 if is_collapsed else theme.SIDEBAR_WIDTH
        self._animation.stop()
        if not is_animated or not self.isVisible():
            self.content.setMaximumWidth(target)
            self.content.setVisible(not is_collapsed)
        else:
            self.content.setVisible(True)
            self._animation.setStartValue(self.content.width() if self.content.isVisible() else 0)
            self._animation.setEndValue(target)
            self._animation.start()
        self.collapsed_changed.emit(is_collapsed)

    def _on_animation_finished(self) -> None:
        if self._is_collapsed:
            self.content.hide()

    def _on_rail_clicked(self, key: str) -> None:
        if key == self._current and not self._is_collapsed:
            self.set_collapsed(True)
            return
        self.show_page(key)

    def _select(self, key: str) -> None:
        self._current = key
        self.stack.setCurrentWidget(self._pages[key])
        self._refresh_title()
        self._sync_buttons()
        self.page_changed.emit(key)

    def _refresh_title(self) -> None:
        title = self._titles.get(self._current, "")
        self.title_label.setText(title() if callable(title) else title)

    def _sync_buttons(self) -> None:
        for name, button in self._buttons.items():
            button.setChecked(name == self._current and not self._is_collapsed)
