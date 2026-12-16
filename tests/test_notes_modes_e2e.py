"""The Notes option of each viewer with pitches, with real clicks on the whole window: its own representation,
the Roll piano roll or the Falling one. Choosing it, seeking with a click on the roll, the zoom with the wheel, the
right click that goes back to the default (Roll in the viewers with a lane, their own in the rest), saving per work
only what differs from the default and coming back on reopening, and the drums falling toward their kit.

It uses the window and the band work of test_song_viewers_e2e (double player, no audio or models)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_song_viewers_e2e import choose_part, choose_viewer, make_song_work, window  # noqa: F401
from test_stage_e2e import bar, english, open_work_in_part  # noqa: F401 (autouse fixtures of the module)
from ui_clicks import reveal, right_click

from zapada.works.view_state import VIEW_FILE_NAME, default_notes_mode, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

# The viewer, the part that feeds it and from which viewer it is reached (the stage opens on the piano).
VIEWERS = (("roll", "piano"), ("tablature", "other"), ("guitar", "other"), ("woodwind", "other"),
           ("voice", "lead_vocals"), ("drum-kit", "drums"))
LEFT = Qt.MouseButton.LeftButton


def wheel(widget, delta: int) -> None:
    center = QPointF(widget.rect().center())
    event = QWheelEvent(center, widget.mapToGlobal(center), QPoint(0, 0), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def click_to_seek(view, canvas) -> bool:
    """Clicks on points of the viewer until one moves playback forward: the roll seeks, the rest do not."""
    width, height = canvas.width(), canvas.height()
    for fraction_y in (0.1, 0.3, 0.5, 0.7, 0.9):
        view.controller.seek(0.0)
        QTest.mouseClick(canvas, LEFT, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(width * 0.8), int(height * fraction_y)))
        if view.controller.clock.now() > 0.4:
            return True
    return False


def window_seconds(canvas) -> float:
    return canvas.window_seconds


def saved_notes(root) -> dict:
    return {viewer: values.get("notes") for viewer, values in
            read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options.items()}


def show_viewer(qtbot, window, viewer: str, part: str) -> None:
    stage = window.work_view.stage
    current = stage.shown_viewers()[0]
    choose_part(qtbot, window, current, part)
    current = stage.shown_viewers()[0]
    if current != viewer:
        choose_viewer(qtbot, window, current, viewer)
    assert stage.shown_viewers() == (viewer,)
    qtbot.waitUntil(lambda: stage.panes[viewer].isVisible() and stage.notes_modes.canvases[viewer].isVisible())
    QApplication.processEvents()


@pytest.mark.parametrize("viewer,part", VIEWERS)
def test_the_notes_option_switches_to_scroll_and_falling_seeks_zooms_and_is_saved(
        qtbot, window, tmp_path, viewer, part):
    # The notes option may sit folded in a panel of the bar (test_viewer_bar_layouts_e2e covers the layouts): each click
    # on it first opens that panel, as a person does.
    window.resize(1920, window.height())
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    show_viewer(qtbot, window, viewer, part)
    canvas, options = stage.notes_modes.canvases[viewer], stage.notes_options[viewer]
    default = default_notes_mode(viewer)
    reveal(options.control)
    assert options.control.isVisible() and options.current_mode() == default and canvas.notes_mode == default
    assert [options.mode_button(key).isVisible() for key in ("", "scroll", "falling")] == [True] * 3
    other = "" if default else "scroll"

    for mode in (other, "falling"):
        reveal(options.control)
        QTest.mouseClick(options.mode_button(mode), LEFT)
        assert canvas.notes_mode == mode and options.current_mode() == mode
        qtbot.waitUntil(lambda mode=mode: saved_notes(root).get(viewer) == mode, timeout=5000)
    for mode in ("scroll", "falling"):
        reveal(options.control)
        QTest.mouseClick(options.mode_button(mode), LEFT)
        # Without notes in the viewer to click on: the click seeks on the roll; the wheel zoom zooms in or out.
        assert click_to_seek(view, canvas), f"{viewer} {mode}"
        before = window_seconds(canvas)
        wheel(canvas, 120)
        assert window_seconds(canvas) < before, f"{viewer} {mode}"
        wheel(canvas, -120)
        assert window_seconds(canvas) == pytest.approx(before)

    right_click(options.control)
    assert canvas.notes_mode == default and options.current_mode() == default
    qtbot.waitUntil(lambda: viewer not in saved_notes(root), timeout=5000)

    reveal(options.control)
    QTest.mouseClick(options.mode_button("falling"), LEFT)
    qtbot.waitUntil(lambda: saved_notes(root).get(viewer) == "falling", timeout=5000)
    view.close_work()
    open_work_in_part(qtbot, window, root, part)
    if stage.shown_viewers() != (viewer,):
        choose_viewer(qtbot, window, stage.shown_viewers()[0], viewer)
    assert stage.shown_viewers() == (viewer,)
    assert canvas.notes_mode == "falling" and options.current_mode() == "falling"


def test_the_v_key_cycles_the_focused_viewer_modes_and_the_palette_chooses_them(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    show_viewer(qtbot, window, "woodwind", "other")
    canvas = stage.notes_modes.canvases["woodwind"]
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTest.mouseClick(canvas, LEFT)
    assert QApplication.focusWidget() is canvas
    modes = []
    for _ in range(3):
        QTest.keyClick(canvas, Qt.Key.Key_V)
        modes.append(canvas.notes_mode)
    # The woodwinds open in Roll: the cycle goes on to Falling, their own lane (Fingering) and back.
    assert modes == ["falling", "", "scroll"]
    window.actions_by_id["notes_mode_falling"].trigger()
    assert canvas.notes_mode == "falling" and view.checked_state("notes_mode_falling") is True
    assert view.checked_state("notes_mode_scroll") is False
    window.actions_by_id["notes_mode_own"].trigger()
    assert canvas.notes_mode == "" and view.checked_state("notes_mode_own") is True


def test_the_drums_in_falling_have_a_column_per_piece_and_seek_by_height(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    show_viewer(qtbot, window, "drum-kit", "drums")
    drums = stage.drums
    QTest.mouseClick(stage.notes_options["drum-kit"].control.button("falling"), LEFT)
    assert drums.is_falling()
    columns = [drums.column_rect(lane) for lane in drums.shown_lanes()]
    assert all(column is not None and column.height() == pytest.approx(drums.hit_line_y()) for column in columns)
    assert columns[-1].right() == pytest.approx(drums.width())
    view.controller.seek(0.0)
    QTest.mouseClick(drums, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(columns[0].center().x().__int__(), 2))
    assert view.controller.clock.now() == pytest.approx(drums.lookahead(), abs=0.5)
    QTest.mouseClick(drums, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(5, int(drums.hit_line_y()) + 30))
    assert view.controller.clock.now() == pytest.approx(drums.lookahead(), abs=0.5)
