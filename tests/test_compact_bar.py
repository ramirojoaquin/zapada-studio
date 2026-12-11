"""CompactBar: the refresh of its minimum and its level always ends, even if the row asks for a width different from the
one it measured
when testing levels (before it was asked again on every re-layout, endlessly, and the window stayed at 100 % of a
core)."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSize
from PySide6.QtWidgets import QHBoxLayout, QLabel

from zapada.app.ui.compact_bar import CompactBar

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
