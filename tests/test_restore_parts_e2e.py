"""Showing again what was closed, with real clicks on the whole window: the video comes back with the Viewer menu and
the strip at its edge; the parts of the piano viewer (keyboard and notes) are toggle buttons in its bar, the last one
cannot be hidden and the state is saved in view.json and restored; a closed viewer comes back with the "Show a viewer"
strip."""
from __future__ import annotations

import pytest
from curated_work import write_curation
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_mix_ui_e2e import make_piano_solo_work
from test_stage_e2e import (
    HEADER,
    bar,
    click,
    click_menu_action,
    english,
    make_band_work,
    open_lane_part,
    open_work,
    window,
)

from zapada.works.view_state import VIEW_FILE_NAME, VIEWERS, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

__all__ = ["english", "window"]

SHORTCUTS = {"keyboard": "Ctrl+2", "roll": "Ctrl+3"}


def click_close_video(qtbot, stage) -> None:
    """The X of the video appears with the mouse over the frame."""
    stage.video_frame.show_corner_button()
    qtbot.waitUntil(stage.video_frame.close_button.isVisible)
    click(stage.video_frame.close_button)


def open_piano(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    assert window.work_view.stage.shown_viewers() == ("piano",)
    return root, window.work_view


def saved_panels(root):
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME).panels


def open_viewer_menu(qtbot, window):
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = window.work_view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    return menu


def chip_of(stage, part):
    return stage.piano_parts_options.chips[part]


def open_viewer_menu_part(qtbot, window, part):
    menu = open_viewer_menu(qtbot, window)
    return menu, menu.part_action_for(part)


@pytest.mark.parametrize("part", ["keyboard", "roll"])
def test_a_part_of_the_piano_viewer_is_a_toggle_in_its_bar_and_the_state_is_saved(qtbot, window, tmp_path, part):
    root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    chip = chip_of(stage, part)
    other = "roll" if part == "keyboard" else "keyboard"
    assert chip.isVisible() and chip.isChecked() and chip.isEnabled()
    assert chip.toolTip().endswith(f"({SHORTCUTS[part]})")

    click(chip)
    assert not stage.visible_parts[part] and not chip.isChecked()
    assert stage.visible_parts[other] and not chip_of(stage, other).isEnabled()
    qtbot.waitUntil(lambda: saved_panels(root)[part] is False, timeout=3000)

    click(chip)
    assert stage.visible_parts[part] and chip.isChecked()
    assert chip_of(stage, other).isEnabled()
    qtbot.waitUntil(lambda: saved_panels(root)[part] is True, timeout=3000)

    click(chip)
    menu, action = open_viewer_menu_part(qtbot, window, part)
    assert action is not None and action.isCheckable() and not action.isChecked()
    assert action.text().endswith("\t" + SHORTCUTS[part])
    click_menu_action(qtbot, menu, action)
    assert stage.visible_parts[part] and chip.isChecked()


def test_the_last_visible_part_of_the_piano_viewer_cannot_be_hidden(qtbot, window, tmp_path):
    root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    click(chip_of(stage, "keyboard"))
    last = chip_of(stage, "roll")
    assert not last.isEnabled() and last.isChecked()
    QTest.mouseClick(last, Qt.MouseButton.LeftButton)
    assert stage.visible_parts["roll"] and stage.shown_viewers() == ("piano",)
    menu, action = open_viewer_menu_part(qtbot, window, "roll")
    click_menu_action(qtbot, menu, action)
    assert stage.visible_parts["roll"] and stage.shown_viewers() == ("piano",)
    assert saved_panels(root)["roll"] is True


def test_the_hidden_parts_are_restored_when_the_work_is_opened_again(qtbot, window, tmp_path):
    root, view = open_piano(qtbot, window, tmp_path)
    click(chip_of(view.stage, "keyboard"))
    qtbot.waitUntil(lambda: saved_panels(root)["keyboard"] is False, timeout=3000)
    open_work(qtbot, window, root)
    # A work opens on the multitrack; the piano comes back with its parts as they were left.
    open_lane_part(qtbot, window, "piano")
    stage = window.work_view.stage
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("piano",), timeout=15000)
    # The work opens again with every part in its lane: the piano part opens to show its viewer.
    open_lane_part(qtbot, window, "piano")
    assert not stage.visible_parts["keyboard"] and stage.visible_parts["roll"]
    assert not chip_of(stage, "keyboard").isChecked() and not chip_of(stage, "roll").isEnabled()
    click(chip_of(stage, "keyboard"))
    assert stage.visible_parts["keyboard"]


def test_no_part_of_the_piano_viewer_has_a_close_button_or_a_restore_strip(qtbot, window, tmp_path):
    _root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    assert not hasattr(stage.keyboard_strip, "close_button") and not hasattr(stage.roll_toolbar, "close_button")
    assert set(stage.restore_buttons) == {"video"}


def test_the_closed_video_comes_back_with_its_strip_and_the_viewer_menu(qtbot, window, tmp_path):
    root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    button = stage.restore_buttons["video"]
    assert not button.isVisible()
    click_close_video(qtbot, stage)
    assert not stage.visible_parts["video"] and button.isVisible()
    assert button.toolTip().endswith("(Ctrl+1)")
    qtbot.waitUntil(lambda: saved_panels(root)["video"] is False, timeout=3000)
    click(button)
    assert stage.visible_parts["video"] and not button.isVisible()
    click_close_video(qtbot, stage)
    menu = open_viewer_menu(qtbot, window)
    assert not menu.part_action_for("video").isChecked()
    click_menu_action(qtbot, menu, menu.part_action_for("video"))
    assert stage.visible_parts["video"] and not button.isVisible()


def test_the_strips_are_not_offered_in_full_screen(qtbot, window, tmp_path):
    _root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    click_close_video(qtbot, stage)
    assert stage.restore_buttons["video"].isVisible()
    stage.set_fullscreen(True, "below")
    assert not any(button.isVisible() for button in stage.restore_buttons.values())
    stage.set_fullscreen(False, "overlay")
    assert stage.restore_buttons["video"].isVisible()


def test_the_piano_parts_are_not_offered_in_the_menu_of_another_viewer(qtbot, window, tmp_path):
    _root, view = open_piano(qtbot, window, tmp_path)
    menu = open_viewer_menu(qtbot, window)
    click_menu_action(qtbot, menu, menu.action_for("roll"))
    assert view.stage.shown_viewers() == ("roll",)
    menu = open_viewer_menu(qtbot, window)
    assert menu.part_action_for("video") is not None
    assert menu.part_action_for("keyboard") is None and menu.part_action_for("roll") is None
    menu.hide()


def test_an_organ_track_in_the_piano_viewer_also_comes_back(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    write_curation(WorkPaths(root), 2.0)
    open_work(qtbot, window, root)
    view = window.work_view
    qtbot.waitUntil(lambda: any(part.instrument == "organ" for part in view.stage_slots.parts), timeout=15000)
    organ = next(part for part in view.stage_slots.parts if part.instrument == "organ")
    open_lane_part(qtbot, window, organ.track)
    stage = view.stage
    assert stage.shown_viewers()[0] == "piano" and view.stage_slots.part_of("piano").track == organ.track
    for part in ("keyboard", "roll"):
        click(chip_of(stage, part))
        assert not stage.visible_parts[part]
        click(chip_of(stage, part))
        assert stage.visible_parts[part]


@pytest.mark.parametrize("viewer", [viewer for viewer in VIEWERS if viewer != "drum-kit"])
def test_each_viewer_closed_with_its_x_comes_back_with_the_strip_and_the_viewer_menu(qtbot, window, tmp_path, viewer):
    open_work(qtbot, window, make_piano_solo_work(tmp_path / "solo"))
    view = window.work_view
    stage = view.stage
    assert stage.shown_viewers() == ("piano",)
    if viewer != "piano":
        menu = open_viewer_menu(qtbot, window)
        action = menu.action_for(viewer)
        if not action.isEnabled():
            pytest.skip(f"{viewer} does not fit this part")
        click_menu_action(qtbot, menu, action)
    assert stage.shown_viewers()[0] == viewer
    click(bar(window, viewer).close_button)
    assert stage.shown_viewers() == () and stage.viewer_restore_button.isVisible()
    click(stage.viewer_restore_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click_menu_action(qtbot, menu, menu.action_for(viewer))
    assert stage.shown_viewers() == (viewer,)
    assert not stage.viewer_restore_button.isVisible()
