"""The score bar: it compacts by levels, like the viewer bar, so opening the score never widens the window. First the
controls with an icon become icon only; then the options (zoom, key and chords) move to the More menu, from the last
to the first."""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from zapada.app.ui import theme
from zapada.app.ui.compact_bar import CompactBar, OverflowMenu
from zapada.app.ui.controls import ChipButton, IconButton, SegmentedControl

# Levels with text before controls start moving to the More menu.
SCORE_BAR_TEXT_LEVELS = 2


class ScoreBar(CompactBar):
    """The top bar of the score viewer; `bar_layout` is the row the viewer arranges."""

    def __init__(self, layout_control: SegmentedControl, sync_chip: ChipButton, sync_label: QLabel,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.layout_control = layout_control
        self.sync_chip = sync_chip
        self.sync_label = sync_label
        self.bar_layout = QHBoxLayout(self)
        self.bar_layout.setSpacing(theme.SPACE_2)
        self.overflow_menu = OverflowMenu(self)
        self.more_button = IconButton("ph.dots-three", lambda: self.tr("More options of the staff"), size=28)
        self.more_button.clicked.connect(lambda: self.overflow_menu.show_below(self.more_button))
        self.more_button.hide()

    def register_overflow(self, controls: list[QWidget]) -> None:
        """The controls that move to the More menu when the bar does not fit (in the bar order)."""
        for control in controls:
            self.overflow_menu.register(control, self.bar_layout)

    def compact_level_count(self) -> int:
        return SCORE_BAR_TEXT_LEVELS + len(self.overflow_menu.slots) + 1

    def apply_compact_level(self, level: int) -> None:
        self.layout_control.set_icon_only(level >= 1)
        self.sync_chip.set_icon_only(level >= 1)
        self.sync_label.setProperty("is_compact", level >= 1)
        self.sync_label.setVisible(level < 1 and bool(self.sync_label.text()))
        in_menu = self.overflow_menu.overflow(max(0, level - SCORE_BAR_TEXT_LEVELS + 1))
        self.more_button.setVisible(bool(in_menu))
