"""Single-row bars that compact by levels when they do not fit: the transport, the viewer bars and the piano notes
bar.

Each bar says what it drops at each level (`apply_compact_level`: labels, chip texts, controls that move to the
More menu). The bar picks the first level at which its row fits the width it has, and its minimum is that of its
most compact level: so a bar never imposes width on the window, and no control is clipped.

`OverflowMenu` is that More menu: a floating panel holding, in order, the controls that do not fit in the bar;
when there is room again they go back to their place in the bar."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QFrame, QLayout, QVBoxLayout, QWidget

from zapada.app.ui import theme


def invalidate_nested(layout: QLayout) -> None:
    """Invalidates a layout and every layout inside it: a control that hides only tells the layout of its window, and
    the nested layouts of the row would keep returning the minimum of the previous level.

    The nested layouts are found as QObject children, never through `itemAt`: the wrapper PySide returns for each
    QWidgetItem stays alive as long as the layout's wrapper, but Qt deletes the item in C++ when its widget leaves the
    layout (the More menu moves controls all the time) without Shiboken knowing. The next C++ object at that address
    then reaches Python as the stale QWidgetItem (`topLevelWidgets()` returned one, with no `isVisible`)."""
    layout.invalidate()
    for nested in layout.findChildren(QLayout):
        nested.invalidate()


class CompactBar(QFrame):
    """A bar that compacts by levels (0 is the whole bar). Subclasses define `compact_level_count` and
    `apply_compact_level`; if the measured row is not the bar's layout (the transport has the timeline above),
    `compact_row`. When something changes the bar's widths without changing its own width (a text, another
    language, a control that appears), the bar recomputes its minimum and its level by itself."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.compact_level = 0
        self._fitted_width = -1
        self._is_fitting = False
        self._is_refresh_pending = False
        self._minimum_width = 0
        self._held_limits: tuple[QSize, QSize] | None = None
        self._is_showing = False

    def compact_level_count(self) -> int:
        raise NotImplementedError

    def apply_compact_level(self, level: int) -> None:
        raise NotImplementedError

    def compact_row(self) -> QLayout:
        return self.layout()

    def refresh_compact_minimum(self) -> None:
        """The bar's minimum is that of its most compact level; afterwards it returns to the level that fits its
        width."""
        self._is_refresh_pending = False
        with self.keeping_outer_size():
            self._minimum_width = self.width_at_level(self.compact_level_count() - 1)
            # The minimum widens the bar if it does not fit (once the size is released): it fits that width.
            self.compact_level_for(max(self.width(), self._minimum_width))
            # The controls stay in place now, without waiting for the next relayout.
            self.layout().activate()
            # What was measured is what the row asks for once settled: the relayout that follows this one does not ask
            # for it again (without this, a row that asks for a different width than the last level tried was
            # refreshed one pass after another, endlessly).
            self._fitted_width = self.compact_row().minimumSize().width()
        if self._held_limits is None:
            self.setMinimumWidth(self._minimum_width)

    @contextmanager
    def keeping_outer_size(self) -> Iterator[None]:
        """While the bar tries levels and layouts, everything around it sees it at the size it has. Showing a control
        makes Qt lay out every ancestor of the bar right away (`QWidget::setVisible`), so each level tried would
        resize the viewer below the bar and move it, and the level chosen would put it back: the viewer jumped and
        was resized several times in a single fit (on a file the work view reloads, a part, the language). Released,
        the layouts around it take the fitted size at once. Nested calls keep the outermost one; a hidden bar has
        nothing around it to move, and one that is being shown has no size of its own yet."""
        if self._held_limits is not None or self._is_showing or not self.isVisible():
            yield
            return
        self._held_limits = (self.minimumSize(), self.maximumSize())
        self.setFixedSize(self.size())
        try:
            yield
        finally:
            minimum, maximum = self._held_limits
            self._held_limits = None
            self.setMaximumSize(maximum)
            self.setMinimumSize(self._minimum_width, minimum.height())
            self._lay_out_ancestors()

    def _lay_out_ancestors(self) -> None:
        """The layouts around the bar take its fitted size right away, once, as Qt does when a control is shown."""
        parent = self.parentWidget()
        while parent is not None and parent.isVisible() and parent.layout() is not None:
            parent.layout().activate()
            if parent.isWindow():
                break
            parent = parent.parentWidget()

    def compact_level_for(self, width: int) -> int:
        """Applies and returns the first level at which the row fits in `width`. While it tries levels, Qt may resize
        the bar (a control that appears changes its height): that does not compact again, and if the width changed
        it compacts again as soon as the event loop returns."""
        self._is_fitting = True
        try:
            with self.keeping_outer_size():
                available = width - self._outer_margins()
                last = self.compact_level_count() - 1
                for level in range(last + 1):
                    self._apply_level(level)
                    self._fitted_width = self._row_minimum_width()
                    if self._fitted_width <= available:
                        return level
                return last
        finally:
            self._is_fitting = False

    def width_at_level(self, level: int) -> int:
        """The width the bar asks for at `level`. It leaves the bar at that level: the caller fits it again."""
        self._is_fitting = True
        try:
            with self.keeping_outer_size():
                self._apply_level(level)
                return self._row_minimum_width() + self._outer_margins()
        finally:
            self._is_fitting = False

    def _apply_level(self, level: int) -> None:
        self.compact_level = level
        with self.keeping_outer_size():
            self.apply_compact_level(level)

    def _outer_margins(self) -> int:
        """Margins outside the measured row (those of the bar's layout, if the row is another one)."""
        row = self.compact_row()
        if row is self.layout():
            return 0
        margins = self.layout().contentsMargins()
        return margins.left() + margins.right()

    def _row_minimum_width(self) -> int:
        """Current minimum of the row. The controls' layouts are recomputed right away, from the inside out, without
        waiting for the event loop: a control that was hidden or changed text counts immediately."""
        for widget in reversed(self.findChildren(QWidget)):
            layout = widget.layout()
            if layout is not None and not widget.isWindow():
                layout.invalidate()
                layout.activate()
        row = self.compact_row()
        invalidate_nested(row)
        return row.minimumSize().width()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() == event.oldSize().width():
            return
        if self._is_fitting:
            self.refresh_soon()
        else:
            self.compact_level_for(event.size().width())

    def refresh_soon(self) -> None:
        """Recomputes the minimum and the level as soon as the event loop returns (only once even if requested
        several times). A hidden bar waits: it measures itself when it is shown."""
        if self.isVisible() and not self._is_refresh_pending:
            self._is_refresh_pending = True
            QTimer.singleShot(0, self, self.refresh_compact_minimum)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._is_showing = True
        try:
            self.refresh_compact_minimum()
        finally:
            self._is_showing = False

    def event(self, event) -> bool:
        """When the layout is rebuilt (already with the children's new sizes) and the row asks for a different width
        than the one measured when compacting, something changed inside: the minimum and the level are recomputed
        as soon as the event loop returns. Without this the controls would overlap or get clipped until the next
        relayout. The relayout generated by
        the compaction itself asks for the same width as the measured one and triggers nothing."""
        is_handled = super().event(event)
        if (event.type() == QEvent.Type.LayoutRequest and self.isVisible() and not self._is_fitting
                and self.compact_row().minimumSize().width() != self._fitted_width):
            self.refresh_soon()
        return is_handled


def settle_layouts(top: QWidget) -> None:
    """Relayouts right away, from the inside out, the visible layouts of `top` and its compact bars. When many texts
    change at once (another language), Qt relayouts them one level per event loop pass: meanwhile the new texts
    stay cut off ("Left h", "Pl...ay") and the bars at the previous language's level."""
    for widget in reversed(top.findChildren(QWidget)):
        if widget.isWindow() or not widget.isVisible():
            continue
        if isinstance(widget, CompactBar):
            widget.refresh_compact_minimum()
        elif widget.layout() is not None:
            widget.layout().invalidate()
            widget.layout().activate()
    if top.layout() is not None:
        top.layout().activate()


@dataclass
class OverflowSlot:
    """A control that can move to the More menu: the bar layout where it lives and its place in it."""

    control: QWidget
    home: QBoxLayout
    index: int


class OverflowMenu(QFrame):
    """A bar's More menu: a floating panel with the controls that do not fit in it, one below the other."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.slots: list[OverflowSlot] = []
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        self.column.setSpacing(theme.SPACE_2)

    def register(self, control: QWidget, home: QBoxLayout) -> None:
        """A bar control that can move to the menu (in the bar's order)."""
        self.slots.append(OverflowSlot(control, home, home.indexOf(control)))

    def candidates(self) -> list[OverflowSlot]:
        """The controls that are shown (those hidden on purpose do not count, wherever they are)."""
        return [slot for slot in self.slots if not slot.control.isHidden()]

    def overflow(self, count: int) -> list[QWidget]:
        """Sends the last `count` shown controls to the menu; the rest go back to the bar. Returns the ones left in
        the menu."""
        candidates = self.candidates()
        count = max(0, min(count, len(candidates)))
        moved = {id(slot.control) for slot in candidates[len(candidates) - count:]}
        for slot in self.slots:
            is_in_menu = slot.control.parentWidget() is self
            if id(slot.control) in moved and not is_in_menu:
                self._move(slot.control, lambda control: self.column.addWidget(control))
            elif id(slot.control) not in moved and is_in_menu:
                self._move(slot.control, lambda control, slot=slot: slot.home.insertWidget(
                    min(slot.index, slot.home.count()), control))
        self._sort_column()
        return [slot.control for slot in self.slots if slot.control.parentWidget() is self]

    @staticmethod
    def _move(control: QWidget, place) -> None:
        """Moves a control keeping whether it was hidden on purpose (changing parent hides it)."""
        is_hidden = control.isHidden()
        place(control)
        control.setVisible(not is_hidden)

    def _sort_column(self) -> None:
        """The menu controls in the bar's order."""
        for slot in self.slots:
            if slot.control.parentWidget() is self:
                self.column.removeWidget(slot.control)
                self.column.addWidget(slot.control)

    def show_below(self, anchor: QWidget) -> None:
        self.adjustSize()
        position = anchor.mapToGlobal(QPoint(anchor.width() - self.sizeHint().width(), anchor.height()))
        self.move(position)
        self.show()
