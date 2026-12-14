"""The main window fits a 1280 x 645 client area (a 1366 x 768 or 1280 x 720 laptop minus taskbar and title bar).

In the library and in a work with each viewer, the Tracks panel and the Jobs panel open its minimum size is never
larger, and the placement puts the whole window on that screen. With ZAPADA_WINDOW_SHOTS=<folder> it saves PNGs of the
library, of a work and of a work with the Jobs panel."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, QSize
from test_layout_fit_e2e import (  # noqa: F401
    PITCHED_VIEWERS,
    band_work,
    choose_viewer,
    english,
    find_clipped_scroll_contents,
    find_cut_texts,
    open_tracks,
    open_work,
    settle,
    widest_minimums,
    window,
)

from zapada.app.window_placement import centered_in, clamp_to_screen

pytestmark = pytest.mark.usefixtures("process_pool")

SMALL_SCREEN = QRect(0, 0, 1280, 645)


def assert_fits_small_screen(qtbot, window, where: str) -> None:
    settle(qtbot)
    hint = window.minimumSizeHint()
    assert hint.width() <= SMALL_SCREEN.width() and hint.height() <= SMALL_SCREEN.height(), (where, hint)
    assert window.size() == SMALL_SCREEN.size(), (where, window.size(), widest_minimums(window, 14))
    cuts = find_cut_texts(window) + find_clipped_scroll_contents(window)
    assert not cuts, f"{where}: cut texts:\n" + "\n".join(str(cut) for cut in cuts)


def save_shot(window, name: str) -> None:
    folder = os.environ.get("ZAPADA_WINDOW_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        window.grab().save(str(Path(folder) / f"{name}.png"))


def test_the_library_and_the_work_fit_a_1280_by_645_screen(qtbot, window, band_work):
    window.resize(SMALL_SCREEN.size())
    assert_fits_small_screen(qtbot, window, "library")
    save_shot(window, "library")

    open_work(qtbot, window, band_work)
    assert_fits_small_screen(qtbot, window, "work")
    open_tracks(window)
    assert_fits_small_screen(qtbot, window, "tracks panel")
    save_shot(window, "work")
    for viewer in PITCHED_VIEWERS:
        choose_viewer(qtbot, window, viewer)
        assert_fits_small_screen(qtbot, window, f"viewer {viewer}")
    choose_viewer(qtbot, window, PITCHED_VIEWERS[0])
    window.jobs_dock.show()
    assert_fits_small_screen(qtbot, window, "work with the Jobs panel")
    save_shot(window, "work-jobs")
    window.jobs_dock.hide()


def test_the_placement_puts_the_whole_window_on_the_small_screen(qtbot, window):
    window.resize(SMALL_SCREEN.size())
    minimum = window.minimumSizeHint()
    centered = centered_in(QSize(1500, 900), SMALL_SCREEN, minimum)
    assert SMALL_SCREEN.contains(centered)
    restored = clamp_to_screen(QRect(QPoint(900, 500), QSize(1500, 900)), SMALL_SCREEN, minimum)
    assert SMALL_SCREEN.contains(restored)
