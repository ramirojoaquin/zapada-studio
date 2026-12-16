"""Resizing the stage with real mouse drags on the whole window: the handle under the top row, the one beside the
video, the one between 2 viewers, the ones inside a viewer (the piano's keyboard and notes, the guitar's fingerboard
and lane, the drum kit, the voice's roll and karaoke), what each one saves in view.json, what comes back on reopening
the work and the double click that returns to the default proportion.

It uses the window, the synthetic band work and the clicks of test_stage_e2e (double player, no audio or models)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_stage_e2e import HEADER, click, english, make_band_work, open_work, open_work_in_part, window  # noqa: F401

from zapada.app.ui.resize_handle import ResizeHandle
from zapada.app.viewers.part_split import FALLING_PART, KIT_WIDTH_PART, MAIN_PART
from zapada.app.viewers.roll_lane import FALLING
from zapada.app.work.stage import DEFAULT_SIZES
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier


def drag(handle, delta: QPoint) -> None:
    """Presses on the middle of the handle, moves the mouse and lets go."""
    QApplication.processEvents()
    assert handle.isVisible(), handle
    start = handle.rect().center()
    QTest.mousePress(handle, LEFT, NO_MODIFIER, start)
    QTest.mouseMove(handle, start + delta)
    QTest.mouseRelease(handle, LEFT, NO_MODIFIER, start + delta)
    QApplication.processEvents()


def double_click(handle) -> None:
    QApplication.processEvents()
    assert handle.isVisible(), handle
    QTest.mouseDClick(handle, LEFT, NO_MODIFIER, handle.rect().center())
    QApplication.processEvents()


def view_file(root):
    return root / "Transcription" / VIEW_FILE_NAME


def saved_shares(qtbot, root, key: str, is_present: bool = True) -> dict:
    qtbot.waitUntil(lambda: (key in read_view_file(view_file(root)).part_shares) == is_present, timeout=3000)
    return read_view_file(view_file(root)).part_shares


def part_handle(stage, viewer: str) -> ResizeHandle:
    handle = stage.panes[viewer].part_handle.visible_handle()
    assert handle is not None, viewer
    return handle


def open_tall_stage(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    window.resize(window.width(), 1400)
    open_work_in_part(qtbot, window, root)
    QApplication.processEvents()
    return root, window.work_view, window.work_view.stage


def keyboard_share(stage) -> float:
    sizes = dict(zip(("keyboard", "roll"), stage.piano_splitter.sizes(), strict=True))
    return sizes["keyboard"] / (sizes["keyboard"] + sizes["roll"])


def show_video_beside(qtbot, window, tmp_path):
    """The synthetic band work has no video: it is taken as a video work, which opens with the video hidden, and the
    header's video switch shows it as the person does (the strip then gives the top row the height the person
    chose)."""
    root, view, stage = open_tall_stage(qtbot, window, tmp_path)
    view.has_video = True
    view._apply_work_layout()
    assert not stage.video_frame.isVisible()
    click(window.header.part_buttons[HEADER["video"]])
    qtbot.waitUntil(stage.video_frame.isVisible, timeout=3000)
    QApplication.processEvents()
    assert stage.video_splitter.is_beside()
    return root, stage


def test_the_handle_under_the_top_row_moves_it_and_a_double_click_resets_it(qtbot, window, tmp_path):
    root, stage = show_video_beside(qtbot, window, tmp_path)
    handle = stage.work_splitter.handle(1)
    top, _viewers = stage.work_splitter.sizes()
    assert top > 0 and handle.cursor().shape() == Qt.CursorShape.SplitVCursor
    drag(handle, QPoint(0, 70))
    moved_top, moved_viewers = stage.work_splitter.sizes()
    assert moved_top > top + 40
    share = saved_shares(qtbot, root, "top-row")["top-row"]
    assert share == pytest.approx(moved_top / (moved_top + moved_viewers), abs=0.005)
    double_click(handle)
    default_top, default_viewers = DEFAULT_SIZES["scroll"][:2]
    reset_top, reset_viewers = stage.work_splitter.sizes()
    assert reset_top / (reset_top + reset_viewers) == pytest.approx(
        default_top / (default_top + default_viewers), abs=0.01)
    assert "top-row" not in saved_shares(qtbot, root, "top-row", is_present=False)


def test_the_handle_between_the_multitrack_and_the_video_moves_it_and_a_double_click_resets_it(
        qtbot, window, tmp_path):
    root, stage = show_video_beside(qtbot, window, tmp_path)
    row = stage.video_splitter
    handle = row.handle(1)
    video = row.sizes()[1]
    assert video > 0 and handle.cursor().shape() == Qt.CursorShape.SplitHCursor
    drag(handle, QPoint(60, 0))
    moved_lead, moved_video = row.sizes()
    assert moved_video < video - 30
    share = saved_shares(qtbot, root, "video-width")["video-width"]
    assert share == pytest.approx(moved_video / (moved_lead + moved_video), abs=0.005)
    double_click(handle)
    assert row.sizes()[1] == video
    assert "video-width" not in saved_shares(qtbot, root, "video-width", is_present=False)


def test_the_handle_between_2_viewers_moves_them_and_a_double_click_evens_them(qtbot, window, tmp_path):
    root, _view, stage = open_tall_stage(qtbot, window, tmp_path)
    click(window.header.part_buttons[HEADER["split"]])
    assert stage.shown_viewers() == ("piano", "staff")
    QApplication.processEvents()
    drag(stage.viewer_splitter.handle(1), QPoint(0, 120))
    top, bottom = stage.split_sizes()
    assert top > bottom + 60
    qtbot.waitUntil(lambda: read_view_file(view_file(root)).split_sizes == (top, bottom), timeout=3000)
    double_click(stage.viewer_splitter.handle(1))
    top, bottom = stage.split_sizes()
    assert abs(top - bottom) <= 2
    qtbot.waitUntil(lambda: read_view_file(view_file(root)).split_sizes == (top, bottom), timeout=3000)


def test_the_piano_keyboard_and_notes_resize_and_come_back_on_reopening(qtbot, window, tmp_path):
    root, view, stage = open_tall_stage(qtbot, window, tmp_path)
    handle = stage.piano_splitter.handle(1)
    before = keyboard_share(stage)
    drag(handle, QPoint(0, 60))
    moved = keyboard_share(stage)
    assert moved > before + 0.05
    assert saved_shares(qtbot, root, "piano")["piano"] == pytest.approx(moved, abs=0.005)
    view.close_work()
    open_work_in_part(qtbot, window, root)
    assert stage.isVisible()
    QApplication.processEvents()
    assert keyboard_share(stage) == pytest.approx(moved, abs=0.02)
    double_click(stage.piano_splitter.handle(1))
    default_keyboard, default_notes = DEFAULT_SIZES["scroll"][2:]
    assert keyboard_share(stage) == pytest.approx(default_keyboard / (default_keyboard + default_notes), abs=0.01)
    saved_shares(qtbot, root, "piano", is_present=False)


def test_the_guitar_fingerboard_and_lane_resize_and_come_back_on_reopening(qtbot, window, tmp_path):
    root, view, stage = open_tall_stage(qtbot, window, tmp_path)
    view.stage_slots.set_slots([StageSlot("guitar")])
    assert stage.shown_viewers() == ("guitar",)
    QApplication.processEvents()
    guitar = stage.panes["guitar"].body
    handle = part_handle(stage, "guitar")
    assert handle.cursor().shape() == Qt.CursorShape.SplitVCursor
    lane_top = guitar.lane_rect().top()
    drag(handle, QPoint(0, -70))
    assert guitar.lane_rect().top() == pytest.approx(lane_top - 70, abs=2)
    share = saved_shares(qtbot, root, "guitar")["guitar"]
    assert share == pytest.approx(guitar.part_shares[MAIN_PART], abs=0.005)
    view.close_work()
    open_work_in_part(qtbot, window, root)
    view.stage_slots.set_slots([StageSlot("guitar")])
    QApplication.processEvents()
    assert stage.shown_viewers() == ("guitar",)
    assert guitar.part_shares == {MAIN_PART: pytest.approx(share, abs=0.005)}
    assert guitar.lane_rect().top() == pytest.approx(lane_top - 70, abs=3)
    double_click(part_handle(stage, "guitar"))
    assert guitar.part_shares == {} and guitar.lane_rect().top() == pytest.approx(lane_top, abs=2)
    saved_shares(qtbot, root, "guitar", is_present=False)


def test_the_falling_roll_of_the_guitar_keeps_its_own_share(qtbot, window, tmp_path):
    root, view, stage = open_tall_stage(qtbot, window, tmp_path)
    view.stage_slots.set_slots([StageSlot("guitar")])
    guitar = stage.panes["guitar"].body
    guitar.set_notes_mode(FALLING)
    QApplication.processEvents()
    roll = guitar.roll_height()
    drag(part_handle(stage, "guitar"), QPoint(0, 50))
    assert guitar.roll_height() == pytest.approx(roll + 50, abs=2)
    shares = saved_shares(qtbot, root, "guitar:falling")
    assert shares["guitar:falling"] == pytest.approx(guitar.part_shares[FALLING_PART], abs=0.005)
    assert "guitar" not in shares


def test_the_drum_kit_resizes_in_the_lanes_and_comes_back_on_reopening(qtbot, window, tmp_path):
    root, view, stage = open_tall_stage(qtbot, window, tmp_path)
    view.stage_slots.show_viewer("drum-kit")
    QApplication.processEvents()
    drums = stage.panes["drum-kit"].body
    handle = part_handle(stage, "drum-kit")
    assert handle.cursor().shape() == Qt.CursorShape.SplitHCursor
    width = drums.kit_width()
    drag(handle, QPoint(60, 0))
    assert drums.kit_width() == pytest.approx(width + 60, abs=2)
    shares = saved_shares(qtbot, root, "drum-kit:kit-width")
    assert shares["drum-kit:kit-width"] == pytest.approx(drums.part_shares[KIT_WIDTH_PART], abs=0.005)
    view.close_work()
    open_work_in_part(qtbot, window, root)
    view.stage_slots.show_viewer("drum-kit")
    QApplication.processEvents()
    assert drums.kit_width() == pytest.approx(width + 60, abs=3)
    double_click(part_handle(stage, "drum-kit"))
    # The default width follows the height of the viewer, which the reopened stage does not repeat to the pixel.
    assert drums.kit_width() == pytest.approx(width, abs=10)
    saved_shares(qtbot, root, "drum-kit:kit-width", is_present=False)


def test_the_voice_roll_and_karaoke_resize_and_reset(qtbot, window, tmp_path):
    root, view, stage = open_tall_stage(qtbot, window, tmp_path)
    view.stage_slots.show_viewer("voice")
    QApplication.processEvents()
    panel = stage.voice_panel
    panel.set_mode("both")
    QApplication.processEvents()
    roll, _karaoke = panel.sizes()
    drag(panel.handle(1), QPoint(-80, 0))
    moved_roll, moved_karaoke = panel.sizes()
    assert moved_roll < roll - 40
    assert saved_shares(qtbot, root, "voice")["voice"] == pytest.approx(
        moved_roll / (moved_roll + moved_karaoke), abs=0.005)
    double_click(panel.handle(1))
    reset_roll, reset_karaoke = panel.sizes()
    assert reset_roll / (reset_roll + reset_karaoke) == pytest.approx(0.62, abs=0.01)
    saved_shares(qtbot, root, "voice", is_present=False)
