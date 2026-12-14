"""Help of the viewer bars: every selector and toggle of every bar has a tooltip, and the "?" button of each bar opens a
popover that lists the controls the bar shows with their explanation. Real clicks, no window of the real app."""
from __future__ import annotations

import pytest
from gpu_raster import video_stand_in
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QSlider, QWidget
from test_stage_e2e import click

from zapada.app.ui.bar_help import HelpEntry, HelpPopover, collect_entries, explain
from zapada.app.ui.live_text import resolve_text
from zapada.app.work.stage import Stage, StageSlot
from zapada.audio.playback_clock import PlaybackClock

CONTROL_TYPES = (QAbstractButton, QComboBox, QSlider)


@pytest.fixture
def stage(qtbot):
    stage = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage)
    stage.resize(1400, 800)
    stage.show()
    return stage


def bars_of(stage: Stage) -> dict[str, QWidget]:
    bars = {viewer: pane.bar for viewer, pane in stage.panes.items()}
    bars["roll-toolbar"] = stage.roll_toolbar
    bars["staff-own-bar"] = stage.score_view.bar
    return bars


def test_every_control_of_every_viewer_bar_has_a_tooltip(stage):
    missing = []
    for name, bar in bars_of(stage).items():
        controls = [control for kind in CONTROL_TYPES for control in bar.findChildren(kind)]
        missing.extend((name, type(control).__name__, control.objectName())
                       for control in controls if not control.toolTip().strip())
    assert missing == []


def test_the_tooltips_of_the_piano_part_toggles_say_what_they_do(stage):
    for chip in stage.piano_parts_options.chips.values():
        assert chip.toolTip().strip()
    stage.set_parts_visible({"roll": False})
    only = stage.piano_parts_options.chips["keyboard"]
    assert not only.isEnabled() and "stays" in only.toolTip()


@pytest.mark.parametrize("viewer", ["piano", "guitar", "drum-kit", "voice", "harmonica", "staff"])
def test_the_help_button_opens_a_popover_with_every_shown_control_explained(qtbot, stage, viewer):
    stage.set_slots((StageSlot(viewer),))
    bar = stage.panes[viewer].bar
    assert bar.isVisible()
    click(bar.help_button)
    popover = bar.help_button.popover
    qtbot.waitUntil(popover.isVisible)
    texts = [label.text() for label in popover.findChildren(QLabel)]
    assert texts and texts[0] == "What each control does"
    entries = collect_entries(bar)
    assert entries
    for entry in entries:
        assert resolve_text(entry.name).strip() and resolve_text(entry.text).strip()
        assert resolve_text(entry.name) in texts and resolve_text(entry.text) in texts
    popover.hide()


def test_the_help_button_of_the_roll_toolbar_lists_its_controls(qtbot, stage):
    stage.set_roll_mode("scroll")
    toolbar = stage.roll_toolbar
    assert toolbar.isVisible()
    click(toolbar.help_button)
    popover = toolbar.help_button.popover
    qtbot.waitUntil(popover.isVisible)
    texts = [label.text() for label in popover.findChildren(QLabel)]
    for name in ("Scroll or Falling", "Zoom"):
        assert name in texts
    assert popover.width() <= 380 and popover.height() <= 460
    popover.hide()


def test_a_hidden_control_is_not_listed_and_equal_names_are_listed_once(qtbot):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton
    bar = QWidget()
    qtbot.addWidget(bar)
    layout = QHBoxLayout(bar)
    first, second, hidden = QPushButton("a"), QPushButton("b"), QPushButton("c")
    for button in (first, second, hidden):
        layout.addWidget(button)
    explain(first, "Zoom", "Makes the notes wider.")
    explain(second, "Zoom", "Makes the notes wider.")
    explain(hidden, "Secret", "Not shown.")
    bar.show()
    hidden.hide()
    assert collect_entries(bar) == [HelpEntry("Zoom", "Makes the notes wider.")]
    assert hidden.toolTip() == "Not shown."
    assert first.toolTip() == "Makes the notes wider."


def test_the_popover_is_a_popup_window(stage):
    popover = stage.roll_toolbar.help_button.popover
    assert isinstance(popover, HelpPopover) and popover.isWindow()


def guitar_bar(qtbot, width: int):
    from zapada.app.viewers.strings.string_viewer_controls import StringViewerOptions, StringViewerSettings
    from zapada.app.viewers.viewer_menus import viewer_icon
    from zapada.instruments.catalog import load_catalog
    stage = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage)
    stage.resize(width, 300)
    stage.show()
    stage.set_slots((StageSlot("guitar"),))
    bar = stage.panes["guitar"].bar
    bar.set_part("Guitar", viewer_icon("guitar"))
    bar.set_viewer("Guitar", viewer_icon("guitar"))
    options = bar.findChildren(StringViewerOptions)[0]
    options.show_settings(StringViewerSettings(), load_catalog().get("guitar"))
    for _ in range(3):
        QApplication.processEvents()
    return bar, options


@pytest.mark.parametrize("width", [1300, 1250, 1200, 1150, 1100, 1000, 900])
def test_no_segment_label_is_elided_at_any_width_with_the_help_button(qtbot, width):
    bar, options = guitar_bar(qtbot, width)
    assert bar.help_button.isVisible()
    for control in (options.labels_control,):
        if not control.isVisible():
            continue
        for button in control._buttons.values():
            if button.isVisible():
                assert button.width() >= button.sizeHint().width(), (width, button.text())
