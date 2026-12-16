"""Measures the viewer bars to set the thresholds of the Automatic bar layout (`zapada.app.ui.bar_layout`).

For every viewer of the stage and every fixed layout (Two rows, Chips, Minimal) it finds the narrowest viewer at which
the bar reads whole: up to the compact level `WHOLE_LEVEL` (the one each bar measures for Automatic), or the one given
with `--level` (0 is every text at full length). It prints one row per viewer and, at the end, the widest of each
layout.

Runs offscreen in English, with the dark theme, a realistic part name and no work open:

    QT_QPA_PLATFORM=offscreen PYTHONPATH=src python scripts/measure-bar-layouts.py [--level 0] [--language es]
"""
from __future__ import annotations

import argparse
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.i18n import install_language
from zapada.app.ui import theme
from zapada.app.ui.bar_layout import FIXED_LAYOUTS
from zapada.app.ui.zone_bar import WHOLE_LEVEL
from zapada.app.viewers.viewer_catalog import VIEWERS
from zapada.app.work.stage import Stage
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.view_state import StageSlot

PART_NAME = "Electric guitar 2"
WIDEST_PANE = 3840


def settle(app: QApplication) -> None:
    for _ in range(4):
        app.processEvents()


def narrowest_width(bar, level: int) -> int:
    """The narrowest bar width whose compact level is at most `level` (binary search on the bar's own fit)."""
    low, high = 120, WIDEST_PANE
    if bar.compact_level_for(high) > level:
        return high
    while high - low > 2:
        middle = (low + high) // 2
        if bar.compact_level_for(middle) <= level:
            high = middle
        else:
            low = middle
    return high


def measure(level: int) -> dict[str, dict[str, int]]:
    app = QApplication.instance()
    stand_in = QWidget()
    stand_in.overlays = []
    stage = Stage(stand_in, PlaybackClock())
    stage.resize(1920, 900)
    stage.show()
    widths: dict[str, dict[str, int]] = {}
    for viewer in VIEWERS:
        stage.set_slots((StageSlot(viewer),))
        settle(app)
        bar = stage.panes[viewer].bar
        bar.set_part(PART_NAME, QIcon())
        widths[viewer] = {}
        for layout in FIXED_LAYOUTS:
            bar.set_layout_setting(layout)
            settle(app)
            widths[viewer][layout.value] = narrowest_width(bar, level)
    return widths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--level", type=int, default=WHOLE_LEVEL, help="highest compact level that counts as whole")
    parser.add_argument("--language", default="en", help="interface language (code of src/zapada/app/i18n)")
    arguments = parser.parse_args()
    app = QApplication(sys.argv)
    theme.apply_theme(theme.DARK, app)
    install_language(arguments.language)
    widths = measure(arguments.level)
    names = [layout.value for layout in FIXED_LAYOUTS]
    print(f"{'viewer':<18}" + "".join(f"{name:>10}" for name in names))
    for viewer, row in widths.items():
        print(f"{viewer:<18}" + "".join(f"{row[name]:>10}" for name in names))
    print(f"{'widest':<18}" + "".join(f"{max(row[name] for row in widths.values()):>10}" for name in names))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
