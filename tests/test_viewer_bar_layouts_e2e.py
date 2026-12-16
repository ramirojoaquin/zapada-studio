"""The 3 layouts of the viewer bars with real clicks on the stage: the bar's own layout menu, the chips that open the
folded zones, the Viewer settings panel of the minimal bar, and Automatic switching on resize without flicker. No
window of the real app (the stage with a stand-in for the video)."""
from __future__ import annotations

import pytest
from gpu_raster import video_stand_in
from layout_checks import find_cut_texts
from PySide6.QtWidgets import QApplication
from ui_clicks import click

from zapada.app.ui.bar_layout import FOLDABLE_ZONES, HYSTERESIS_PIXELS, BarLayout, Zone
from zapada.app.work.stage import Stage, StageSlot
from zapada.audio.playback_clock import PlaybackClock

VIEWERS = ("piano", "guitar", "percussion", "voice")


@pytest.fixture
def stage(qtbot):
    stage = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage)
    # What the work view does with the choice of a bar: every bar takes it (and Settings saves it).
    stage.bar_layout_requested.connect(stage.set_bar_layout)
    stage.resize(1900, 900)
    stage.show()
    qtbot.waitExposed(stage)
    return stage


def settle(passes: int = 4) -> None:
    for _ in range(passes):
        QApplication.processEvents()


def choose_layout(qtbot, bar, layout: BarLayout) -> None:
    click(bar.layout_button)
    menu = bar.layout_button.menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    click(menu, menu.actionGeometry(bar.layout_button.actions_by_layout[layout]).center())
    qtbot.waitUntil(lambda: not menu.isVisible(), timeout=3000)
    settle()


def assert_reads_whole(bar) -> None:
    assert bar.minimumWidth() <= bar.width()
    assert not find_cut_texts(bar)


@pytest.mark.parametrize("viewer", VIEWERS)
def test_each_layout_places_the_same_zones_and_its_chips_open_them(qtbot, stage, viewer):
    stage.set_slots((StageSlot(viewer),))
    settle()
    bar = stage.panes[viewer].bar

    choose_layout(qtbot, bar, BarLayout.TWO_ROWS)
    assert bar.layout_setting == bar.bar_layout == BarLayout.TWO_ROWS
    assert bar.second_row.isVisible() and bar.zones[Zone.PART].isVisible() and bar.zones[Zone.WINDOW].isVisible()
    assert bar.zones[Zone.VIEW].isVisible() or not bar.zones[Zone.VIEW].has_shown_controls()
    assert_reads_whole(bar)

    choose_layout(qtbot, bar, BarLayout.CHIPS)
    assert bar.bar_layout == BarLayout.CHIPS and not bar.second_row.isVisible()
    assert bar.folded == frozenset(FOLDABLE_ZONES)
    chips = [chip for zone, chip in bar.fold_chips.items() if bar.zones[zone].has_shown_controls()]
    assert chips and all(chip.isVisible() for chip in chips)
    for chip in chips:
        click(chip)
        qtbot.waitUntil(chip.panel.isVisible, timeout=3000)
        assert not find_cut_texts(chip.panel)
        chip.panel.hide()
    assert_reads_whole(bar)

    choose_layout(qtbot, bar, BarLayout.MINIMAL)
    assert bar.bar_layout == BarLayout.MINIMAL
    assert not any(chip.isVisible() for chip in bar.fold_chips.values())
    click(bar.settings_chip)
    panel = bar.settings_panel
    qtbot.waitUntil(panel.isVisible, timeout=3000)
    assert [zone for zone in FOLDABLE_ZONES if bar.zones[zone].isVisible()] == \
        [zone for zone in FOLDABLE_ZONES if bar.zones[zone].has_shown_controls()]
    panel.hide()
    assert_reads_whole(bar)

    choose_layout(qtbot, bar, BarLayout.AUTOMATIC)
    assert bar.layout_setting == BarLayout.AUTOMATIC
    # The choice reaches every bar, as the setting does.
    assert {pane.bar.layout_setting for pane in stage.panes.values()} == {BarLayout.AUTOMATIC}


def pane_size(stage, viewer: str, width: int, height: int) -> None:
    """Resizes the stage so the pane of `viewer` gets `width` x `height`."""
    pane = stage.panes[viewer]
    stage.resize(stage.width() + width - pane.width(), stage.height() + height - pane.height())
    settle()
    assert (pane.width(), pane.height()) == (width, height)


def test_automatic_switches_on_resize_with_a_margin_and_without_flicker(qtbot, stage, monkeypatch):
    stage.set_slots((StageSlot("piano"),))
    settle()
    bar = stage.panes["piano"].bar
    assert bar.layout_setting == BarLayout.AUTOMATIC
    pane_size(stage, "piano", 1800, 700)
    assert bar.bar_layout == BarLayout.TWO_ROWS
    thresholds = bar.layout_thresholds()
    assert 400 < thresholds.two_rows_width < 1800 and 400 < thresholds.chips_width < 1800
    edge = thresholds.two_rows_width

    # Just under the threshold it stays: the margin keeps a size on the edge from flipping.
    pane_size(stage, "piano", edge - HYSTERESIS_PIXELS // 2, 700)
    assert bar.bar_layout == BarLayout.TWO_ROWS
    pane_size(stage, "piano", edge - 2 * HYSTERESIS_PIXELS, 700)
    assert bar.bar_layout in (BarLayout.CHIPS, BarLayout.MINIMAL)
    # Coming back, two rows waits for the margin too (it may take chips meanwhile, never two rows).
    pane_size(stage, "piano", edge + HYSTERESIS_PIXELS // 2, 700)
    assert bar.bar_layout != BarLayout.TWO_ROWS
    pane_size(stage, "piano", edge + 2 * HYSTERESIS_PIXELS, 700)
    assert bar.bar_layout == BarLayout.TWO_ROWS
    assert_reads_whole(bar)

    # A low viewer gives no second row, whatever its width.
    pane_size(stage, "piano", 1800, 260)
    assert bar.bar_layout != BarLayout.TWO_ROWS

    # Once settled, the event loop does not move the bar again (no relayout loop).
    changes = []
    original = bar.set_bar_layout
    monkeypatch.setattr(bar, "set_bar_layout", lambda layout: (changes.append(layout), original(layout)))
    layouts = set()
    for _ in range(10):
        QApplication.processEvents()
        layouts.add(bar.bar_layout)
    assert len(layouts) == 1 and all(layout == bar.bar_layout for layout in changes)


def test_a_fixed_layout_does_not_follow_the_size(qtbot, stage):
    stage.set_slots((StageSlot("guitar"),))
    settle()
    bar = stage.panes["guitar"].bar
    choose_layout(qtbot, bar, BarLayout.CHIPS)
    for width in (1800, 900, 700):
        pane_size(stage, "guitar", width, 600)
        assert bar.bar_layout == BarLayout.CHIPS


@pytest.mark.parametrize("viewer", VIEWERS)
def test_a_settled_bar_stays_still(qtbot, stage, monkeypatch, viewer):
    """Measuring the widths of Automatic moves the bar through other levels (a text hides and shows again): that must
    not ask for another fit, or the bar refits on every pass of the event loop."""
    stage.set_slots((StageSlot(viewer),))
    bar = stage.panes[viewer].bar
    bar.source_control.show()
    settle(8)
    refits = []
    refit = type(bar).refresh_compact_minimum
    monkeypatch.setattr(type(bar), "refresh_compact_minimum", lambda self: (refits.append(self), refit(self)))
    bar.refresh_compact_minimum()
    settle(8)
    assert len(refits) <= len(stage.panes) + 1, len(refits)
