"""CompactBar: the refresh of its minimum and its level always ends, even if the row asks for a width different from the
one it measured
when testing levels (before it was asked again on every re-layout, endlessly, and the window stayed at 100 % of a
core)."""
from __future__ import annotations

import gc

from PySide6.QtCore import QCoreApplication, QSize
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget, QWidgetItem

from zapada.app.ui.compact_bar import CompactBar, invalidate_nested
from zapada.app.work.stage_bars import ViewerBar

MEASURED_WIDTH = 50
SETTLED_WIDTH = 80


class WidthDependsOnFitting(QLabel):
    """It asks for one width when measuring the levels and another once settled (like a control that grows when it
    finishes compacting)."""

    def __init__(self, bar: CompactBar) -> None:
        super().__init__("texto")
        self.bar = bar

    def minimumSizeHint(self) -> QSize:
        return QSize(MEASURED_WIDTH if self.bar._is_fitting else SETTLED_WIDTH, 20)


class UnsettledBar(CompactBar):
    def __init__(self) -> None:
        super().__init__()
        self.label = WidthDependsOnFitting(self)
        QHBoxLayout(self).addWidget(self.label)
        self.refresh_count = 0

    def compact_level_count(self) -> int:
        return 2

    def apply_compact_level(self, level: int) -> None:
        self.label.setText("texto largo" if level == 0 else "t")

    def refresh_compact_minimum(self) -> None:
        self.refresh_count += 1
        super().refresh_compact_minimum()


def test_refresh_settles_instead_of_rearming_itself(qtbot) -> None:
    bar = UnsettledBar()
    qtbot.addWidget(bar)
    bar.show()
    qtbot.waitUntil(lambda: bar.refresh_count > 0)
    for _ in range(20):
        QCoreApplication.processEvents()
    settled = bar.refresh_count
    for _ in range(20):
        QCoreApplication.processEvents()
    assert bar.refresh_count == settled
    assert settled <= 3


def live_widget_item_wrappers() -> int:
    """Python wrappers of QWidgetItem still alive. PySide keeps the one `QLayout.itemAt` returns alive as long as the
    layout's wrapper, and Qt deletes the item in C++ without telling Shiboken: each one is a stale address waiting to
    be reused by another C++ object."""
    gc.collect()
    # By type and not isinstance: isinstance reads __class__, which raises on a weakref.proxy whose object died.
    return sum(issubclass(type(candidate), QWidgetItem) for candidate in gc.get_objects())


class CountingLayout(QHBoxLayout):
    def __init__(self) -> None:
        super().__init__()
        self.invalidations = 0

    def invalidate(self) -> None:
        self.invalidations += 1
        super().invalidate()


def test_invalidating_the_nested_layouts_leaves_no_layout_item_wrappers(qtbot) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    row = QHBoxLayout(host)
    nested, innermost = CountingLayout(), CountingLayout()
    row.addWidget(QLabel("direct"))
    row.addLayout(nested)
    nested.addWidget(QLabel("nested"))
    nested.addLayout(innermost)
    innermost.addWidget(QLabel("innermost"))
    before = live_widget_item_wrappers()
    nested.invalidations = innermost.invalidations = 0
    invalidate_nested(row)
    assert nested.invalidations > 0 and innermost.invalidations > 0
    assert live_widget_item_wrappers() == before


def test_the_viewer_bar_registers_its_options_in_order_without_layout_item_wrappers(qtbot) -> None:
    bar = ViewerBar()
    qtbot.addWidget(bar)
    options = QWidget()
    row = QHBoxLayout(options)
    buttons = [QPushButton(name) for name in ("first", "second", "third")]
    buttons[1].setObjectName("Named")  # a control with an object name is still found
    row.addWidget(buttons[1])
    row.insertWidget(0, buttons[0])
    row.addStretch()
    row.addWidget(buttons[2])
    before = live_widget_item_wrappers()
    bar.add_options(options)
    assert [slot.control for slot in bar.overflow_menu.slots[-3:]] == buttons
    assert [slot.index for slot in bar.overflow_menu.slots[-3:]] == [0, 1, 3]
    assert live_widget_item_wrappers() == before
