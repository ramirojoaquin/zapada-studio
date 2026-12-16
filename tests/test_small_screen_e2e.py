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
    HEADER_SPLIT_BUTTON,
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
from test_stage_e2e import click, open_lane_part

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


# The available areas of a 1366 x 768 laptop at 100 % and at 125 % scaling, minus the taskbar.
SMALLEST_SCREENS = (QSize(1280, 672), QSize(1093, 574))


def smallest_size(qtbot, window) -> QSize:
    """What the main window shrinks to when it is made as small as it allows."""
    window.resize(200, 200)
    settle(qtbot)
    settle(qtbot)
    return window.size()


def smallest_sizes_of_every_screen(qtbot, window, root) -> dict[str, QSize]:
    """The smallest size of the main window in the library and in each state of an open work."""
    sizes = {"library": smallest_size(qtbot, window)}
    open_work(qtbot, window, root)
    open_tracks(window)
    sizes["multitrack with Tracks"] = smallest_size(qtbot, window)
    open_lane_part(qtbot, window, "piano")
    for viewer in PITCHED_VIEWERS:
        choose_viewer(qtbot, window, viewer)
        sizes[f"viewer {viewer}"] = smallest_size(qtbot, window)
    choose_viewer(qtbot, window, "piano")
    roll_controls = window.work_view.stage.roll_controls
    if roll_controls.spectrogram_check.isEnabled():
        click(roll_controls.spectrogram_check)
    sizes["piano with spectrogram"] = smallest_size(qtbot, window)
    click(window.header.part_buttons[HEADER_SPLIT_BUTTON])
    sizes["split"] = smallest_size(qtbot, window)
    sidebar = window.work_view.sidebar
    for page in sidebar.pages():
        if sidebar.is_page_available(page) and page != sidebar.current_page():
            click(sidebar._buttons[page])
        sizes[f"panel {page}"] = smallest_size(qtbot, window)
    return sizes


def test_no_screen_of_the_app_asks_for_more_than_a_1093_by_574_area(qtbot, window, band_work):
    sizes = smallest_sizes_of_every_screen(qtbot, window, band_work)
    area = SMALLEST_SCREENS[-1]
    too_large = {where: (size.width(), size.height()) for where, size in sizes.items()
                 if size.width() > area.width() or size.height() > area.height()}
    assert not too_large, f"larger than {area.width()} x {area.height()}: {too_large}"


@pytest.mark.parametrize("area_size", SMALLEST_SCREENS, ids=lambda size: f"{size.width()}x{size.height()}")
@pytest.mark.parametrize("is_maximized", [False, True], ids=["window", "maximized"])
def test_the_window_opens_inside_the_available_area_of_a_small_screen(qtbot, window, monkeypatch, area_size,
                                                                       is_maximized):
    area = QRect(QPoint(0, 40), area_size)
    monkeypatch.setattr(window, "available_screen_area", lambda: area)
    window.settings.window_geometry = (900, 500, 1500, 900)
    window.settings.is_window_maximized = is_maximized
    # The offscreen platform has no window manager: the geometry that matters is the one the placement sets.
    monkeypatch.setattr(window, "show", lambda: None)
    monkeypatch.setattr(window, "showMaximized", lambda: None)
    window.show_in_place()
    assert window.minimumSizeHint().width() <= area.width() and window.minimumSizeHint().height() <= area.height()
    assert area.contains(window.geometry()), (window.geometry(), area)
