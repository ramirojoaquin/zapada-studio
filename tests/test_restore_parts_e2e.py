"""Showing again what was closed with its X, with real clicks on the whole window: the video and, in the piano viewer,
the keyboard and the notes come back with the Viewer menu (checkable, with their shortcut) and with the strip at the
edge where they were; a closed viewer comes back with the "Show a viewer" strip. The state is saved in view.json as
always."""
from __future__ import annotations

import pytest
from curated_work import write_curation
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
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

from zapada.app.i18n import install_language
from zapada.works.view_state import VIEW_FILE_NAME, VIEWERS, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

__all__ = ["english", "window"]

PIANO_PART_TEXTS = {"keyboard": {"en": "Show the keyboard", "es": "Mostrar el teclado"},
                    "roll": {"en": "Show the notes", "es": "Mostrar las notas"}}
SHORTCUTS = {"keyboard": "Ctrl+2", "roll": "Ctrl+3"}
CLOSE_BUTTONS = {"keyboard": lambda stage: stage.keyboard_strip.close_button,
                 "roll": lambda stage: stage.roll_toolbar.close_button}


def click_close_video(qtbot, stage) -> None:
    """The X of the video appears with the mouse over the frame."""
    stage.video_frame.show_corner_button()
    qtbot.waitUntil(stage.video_frame.close_button.isVisible)
    click(stage.video_frame.close_button)


def open_piano(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "banda")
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


@pytest.mark.parametrize("language", ["en", "es"])
@pytest.mark.parametrize("part", ["keyboard", "roll"])
def test_a_part_of_the_piano_viewer_comes_back_with_its_strip_and_the_viewer_menu(qtbot, window, tmp_path, part,
                                                                                language):
    root, view = open_piano(qtbot, window, tmp_path)
    install_language(language)
    stage = view.stage
    button = stage.restore_buttons[part]
    assert not button.isVisible()

    click(CLOSE_BUTTONS[part](stage))
    assert not stage.visible_parts[part] and button.isVisible()
    assert button.text() == PIANO_PART_TEXTS[part][language]
    assert button.toolTip().endswith(f"({SHORTCUTS[part]})")
    qtbot.waitUntil(lambda: saved_panels(root)[part] is False, timeout=3000)

    click(button)
    assert stage.visible_parts[part] and not button.isVisible()
    qtbot.waitUntil(lambda: saved_panels(root)[part] is True, timeout=3000)

    click(CLOSE_BUTTONS[part](stage))
    assert button.isVisible()
    menu = open_viewer_menu(qtbot, window)
    action = menu.part_action_for(part)
    assert action is not None and action.isCheckable() and not action.isChecked()
    assert action.text().endswith("\t" + SHORTCUTS[part])
    other = "roll" if part == "keyboard" else "keyboard"
    assert menu.part_action_for(other).isChecked()
    click_menu_action(qtbot, menu, action)
    assert stage.visible_parts[part] and not button.isVisible()
    qtbot.waitUntil(lambda: saved_panels(root)[part] is True, timeout=3000)

    menu = open_viewer_menu(qtbot, window)
    assert menu.part_action_for(part).isChecked()
    menu.hide()


def test_the_strips_stay_at_the_edge_of_each_part_in_scroll_and_falling(qtbot, window, tmp_path):
    _root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    splitter_top = lambda: stage.piano_splitter.mapToGlobal(QPoint(0, 0)).y()

    def close_and_restore(part: str, is_above: bool) -> None:
        click(CLOSE_BUTTONS[part](stage))
        QApplication.processEvents()
        top = stage.restore_buttons[part].mapToGlobal(QPoint(0, 0)).y()
        assert (top < splitter_top()) == is_above, (part, top, splitter_top())
        click(stage.restore_buttons[part])
        assert stage.visible_parts[part]

    assert stage.roll_mode == "scroll"
    close_and_restore("keyboard", True)
    close_and_restore("roll", False)
    view.set_roll_mode("falling")
    QApplication.processEvents()
    close_and_restore("roll", True)
    close_and_restore("keyboard", False)


def test_hiding_the_last_part_removes_the_piano_and_the_menu_brings_it_back_with_both_parts(qtbot, window, tmp_path):
    _root, view = open_piano(qtbot, window, tmp_path)
    stage = view.stage
    click(stage.keyboard_strip.close_button)
    menu = open_viewer_menu(qtbot, window)
    click_menu_action(qtbot, menu, menu.part_action_for("roll"))
    assert not stage.visible_parts["roll"] and stage.shown_viewers() == ()
    assert stage.viewer_restore_button.isVisible()
    for part in ("keyboard", "roll"):
        assert not stage.restore_buttons[part].isVisible()
    click(stage.viewer_restore_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click_menu_action(qtbot, menu, menu.action_for("piano"))
    assert stage.shown_viewers() == ("piano",)
    assert stage.visible_parts["keyboard"] and stage.visible_parts["roll"]
    assert not stage.viewer_restore_button.isVisible()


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
    root = make_band_work(tmp_path / "banda")
    write_curation(WorkPaths(root), 2.0)
    open_work(qtbot, window, root)
    view = window.work_view
    qtbot.waitUntil(lambda: any(part.instrument == "organ" for part in view.stage_slots.parts), timeout=15000)
    organ = next(part for part in view.stage_slots.parts if part.instrument == "organ")
    open_lane_part(qtbot, window, organ.track)
    stage = view.stage
    assert stage.shown_viewers()[0] == "piano" and view.stage_slots.part_of("piano").track == organ.track
    for part in ("keyboard", "roll"):
        click(CLOSE_BUTTONS[part](stage))
        assert stage.restore_buttons[part].isVisible()
        click(stage.restore_buttons[part])
        assert stage.visible_parts[part] and not stage.restore_buttons[part].isVisible()
    click(stage.roll_toolbar.close_button)
    menu = open_viewer_menu(qtbot, window)
    click_menu_action(qtbot, menu, menu.part_action_for("roll"))
    assert stage.visible_parts["roll"]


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
