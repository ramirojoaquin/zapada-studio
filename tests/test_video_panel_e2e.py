"""Video panel with real clicks: it sits beside the multitrack, over the viewers; the Video button of the header hides
and shows it and view.json keeps it per work. Full screen from the multitrack shows the video alone; from a viewer, the
viewer goes over the video and the bar of full screen (viewer on or off, Part, Viewer, View as and the floating
keyboard) acts on it. mpv keeps 1 player and the video widget never moves, so its time stays with the mixer clock after
each move. mpv runs without audio or video output; the render context of the video is simulated as in
test_playback_open_e2e."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from test_playback_open_e2e import RenderContextSimulator
from ui_clicks import click

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.player import mpv_video
from zapada.app.settings import AppSettings
from zapada.app.viewers.viewer_catalog import PIANO_VIEWER, ROLL_VIEWER
from zapada.app.work.stage import KEYBOARD_BELOW, KEYBOARD_FLOATING, KEYBOARD_HIDDEN
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file, write_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

SECONDS = 12.0
# mpv and the mixer clock may differ by about 1 frame of the clock and the time mpv takes to report its position.
SYNC_TOLERANCE_SECONDS = 0.25


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    install_language("en")
    monkeypatch.setenv("ZAPADA_AUDIO_DEVICE", "null")
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: pytest.fail(f"warning: {args[1:]}"))
    monkeypatch.setattr(mpv_video, "is_headless", lambda: True)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    main.resize(1600, 1000)
    main.show()
    assert QTest.qWaitForWindowActive(main)
    yield main
    main.work_view.shutdown()


@pytest.fixture
def video_work(tmp_path) -> Path:
    return make_mix_work(tmp_path / "video-work", seconds=SECONDS, with_video=True).root


@pytest.fixture
def audio_work(tmp_path) -> Path:
    paths = make_mix_work(tmp_path / "audio-work", seconds=SECONDS)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    paths.work_file.write_text(json.dumps({**document, "kind": "audio"}), encoding="utf-8")
    return paths.root


def open_work(qtbot, window, root: Path) -> None:
    view = window.work_view
    simulator = RenderContextSimulator(view.video)
    window.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    if view.has_video:
        qtbot.waitUntil(lambda: simulator.is_ready, timeout=5000)
    qtbot.waitUntil(lambda: view.controller.player.path is not None or not view.has_video, timeout=5000)
    qtbot.waitUntil(lambda: "guitar" in view.multitrack.view.headers, timeout=15000)
    qtbot.waitUntil(lambda: not view._is_awaiting_render_context(), timeout=5000)
    QApplication.processEvents()


def open_work_showing_video(qtbot, window, root: Path) -> None:
    """A work opens with the video hidden: the header's video switch shows it, as the person does."""
    open_work(qtbot, window, root)
    click(video_button(window))
    qtbot.waitUntil(video_panel(window).isVisible, timeout=3000)
    QApplication.processEvents()


def video_button(window):
    return window.header.part_buttons[0]


def video_panel(window):
    return window.work_view.stage.video_frame


def open_guitar(qtbot, window) -> None:
    view = window.work_view
    click(view.multitrack.view.headers["guitar"].open_button)
    qtbot.waitUntil(lambda: view.stage.isVisible() and view.requested_part_track == "guitar", timeout=5000)


def enter_fullscreen(qtbot, window) -> None:
    click(window.header.fullscreen_button)
    qtbot.waitUntil(lambda: window.work_view.is_fullscreen, timeout=3000)
    QApplication.processEvents()


def leave_fullscreen(qtbot, window) -> None:
    QTest.keyClick(window, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not window.work_view.is_fullscreen, timeout=3000)
    QApplication.processEvents()


def saved_view(root: Path):
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME)


def is_over_video(window) -> bool:
    stage = window.work_view.stage
    return stage.video_frame.overlay_stage is stage and stage.parent() is stage.video_frame and stage.isVisible()


def test_the_video_button_hides_and_shows_the_panel_with_the_multitrack_and_with_a_viewer(qtbot, window, video_work):
    open_work_showing_video(qtbot, window, video_work)
    view = window.work_view
    panel = video_panel(window)
    assert view.multitrack.view.isVisible() and not view.stage.isVisible()
    assert panel.isVisible()
    lanes_right = view.multitrack.view.mapTo(view, QPoint(view.multitrack.view.width(), 0)).x()
    assert panel.mapTo(view, QPoint(0, 0)).x() >= lanes_right
    assert panel.mapTo(view, QPoint(0, 0)).y() == view.multitrack.view.mapTo(view, QPoint(0, 0)).y()
    click(video_button(window))
    qtbot.waitUntil(lambda: not panel.isVisible(), timeout=3000)
    assert view.multitrack.view.isVisible()
    click(video_button(window))
    qtbot.waitUntil(panel.isVisible, timeout=3000)
    open_guitar(qtbot, window)
    assert panel.isVisible() and view.stage.has_shown_viewer()
    assert panel.mapTo(view, QPoint(0, panel.height())).y() <= view.stage.mapTo(view, QPoint(0, 0)).y()
    assert view.stage.width() == view.work_area.width()
    click(video_button(window))
    qtbot.waitUntil(lambda: not panel.isVisible(), timeout=3000)
    assert view.stage.isVisible()
    row = view.video_splitter
    row_bottom = row.mapTo(view, QPoint(0, row.height())).y()
    qtbot.waitUntil(lambda: view.stage.mapTo(view, QPoint(0, 0)).y() - row_bottom <= view.work_area.handleWidth() + 1)
    assert saved_view(video_work).panels["video"] is False
    click(video_button(window))
    qtbot.waitUntil(panel.isVisible, timeout=3000)
    assert saved_view(video_work).panels["video"] is True


def test_a_new_work_opens_with_the_video_hidden_and_the_switch_shows_it(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    assert view.has_video and not video_panel(window).isVisible()
    qtbot.waitUntil(lambda: view.multitrack.view.width() == view.stage.video_splitter.width(), timeout=3000)
    assert view.controller.player.path is not None
    click(video_button(window))
    qtbot.waitUntil(video_panel(window).isVisible, timeout=3000)
    qtbot.waitUntil(lambda: saved_view(video_work).panels["video"] is True, timeout=3000)


def test_a_saved_view_with_the_video_shown_restores_it_shown(qtbot, window, video_work):
    view_file = video_work / "Transcription" / VIEW_FILE_NAME
    saved = read_view_file(view_file)
    write_view_file(view_file, replace(saved, panels={**saved.panels, "video": True}))
    open_work(qtbot, window, video_work)
    assert video_panel(window).isVisible()


def test_the_hidden_panel_and_its_size_come_back_when_the_work_is_opened_again(qtbot, window, video_work):
    open_work_showing_video(qtbot, window, video_work)
    view = window.work_view
    splitter = view.stage.video_splitter
    assert splitter.is_beside()
    handle = splitter.handle(1)
    start = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(handle, start + QPoint(120, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(120, 0))
    qtbot.waitUntil(lambda: "video-width" in saved_view(video_work).part_shares, timeout=3000)
    share = saved_view(video_work).part_shares["video-width"]
    assert 0.05 <= share <= 0.95
    sizes = splitter.sizes()
    assert share == pytest.approx(sizes[1] / sum(sizes), abs=0.01)
    click(video_button(window))
    qtbot.waitUntil(lambda: not video_panel(window).isVisible(), timeout=3000)
    qtbot.waitUntil(lambda: view.multitrack.view.width() == splitter.width(), timeout=3000)
    window.show_library()
    open_work(qtbot, window, video_work)
    assert not video_panel(window).isVisible()
    assert saved_view(video_work).part_shares["video-width"] == share
    click(video_button(window))
    qtbot.waitUntil(video_panel(window).isVisible, timeout=3000)
    QApplication.processEvents()
    sizes = splitter.sizes()
    assert sizes[1] / sum(sizes) == pytest.approx(share, abs=0.02)


def test_the_video_width_follows_its_ratio_and_a_double_click_on_the_handle_goes_back_to_it(
        qtbot, window, video_work):
    open_work_showing_video(qtbot, window, video_work)
    splitter = window.work_view.stage.video_splitter
    video_width = splitter.sizes()[1]
    assert video_width <= splitter.width() // 2
    handle = splitter.handle(1)
    start = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(handle, start + QPoint(100, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(100, 0))
    qtbot.waitUntil(lambda: splitter.sizes()[1] < video_width - 50, timeout=3000)
    QTest.mouseDClick(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, handle.rect().center())
    qtbot.waitUntil(lambda: splitter.sizes()[1] == video_width, timeout=3000)
    assert "video-width" not in saved_view(video_work).part_shares


def test_a_narrow_window_stacks_the_video_above_the_multitrack(qtbot, window, video_work):
    window.resize(900, 900)
    open_work_showing_video(qtbot, window, video_work)
    view = window.work_view
    splitter = view.stage.video_splitter
    assert not splitter.is_beside()
    panel = video_panel(window)
    assert panel.mapTo(view, QPoint(0, panel.height())).y() <= view.multitrack.view.mapTo(view, QPoint(0, 0)).y() + 1
    assert panel.width() == view.multitrack.view.width()
    window.resize(1600, 1000)
    qtbot.waitUntil(splitter.is_beside, timeout=3000)


def test_without_a_saved_share_the_row_takes_at_most_40_percent_and_a_saved_share_wins(
        qtbot, window, video_work):
    """A layout saved by an older run (the top row over half of the height) no longer leaves the viewers little."""
    view = window.work_view
    view.settings.set_splitter_sizes(view.stage.roll_mode, [700, 300, 104, 300])
    open_work_showing_video(qtbot, window, video_work)
    open_guitar(qtbot, window)
    sizes = view.work_area.sizes()
    assert sizes[0] / sum(sizes) == pytest.approx(0.4, abs=0.02)
    window.show_library()
    view_file = video_work / "Transcription" / VIEW_FILE_NAME
    write_view_file(view_file, replace(read_view_file(view_file), part_shares={"top-row": 0.7}))
    open_work(qtbot, window, video_work)
    open_guitar(qtbot, window)
    sizes = view.work_area.sizes()
    assert sizes[0] / sum(sizes) == pytest.approx(0.7, abs=0.02)


def test_the_sizes_of_the_row_and_the_viewer_survive_hiding_the_video_closing_the_viewer_and_reopening(
        qtbot, window, video_work):
    open_work_showing_video(qtbot, window, video_work)
    view = window.work_view
    row = view.video_splitter
    open_guitar(qtbot, window)
    QApplication.processEvents()
    with_viewer = view.work_area.sizes()
    assert with_viewer[0] > 0 and with_viewer[1] > 0 and view.stage.width() == view.work_area.width()
    video_handle = row.handle(1)
    start = video_handle.rect().center()
    QTest.mousePress(video_handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(video_handle, start + QPoint(-90, 0))
    QTest.mouseRelease(video_handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(-90, 0))
    row_handle = view.work_area.handle(1)
    start = row_handle.rect().center()
    QTest.mousePress(row_handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(row_handle, start + QPoint(0, 60))
    QTest.mouseRelease(row_handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(0, 60))
    qtbot.waitUntil(lambda: {"video-width", "top-row"} <= set(saved_view(video_work).part_shares), timeout=3000)
    shares = saved_view(video_work).part_shares
    video_share = row.sizes()[1] / sum(row.sizes())
    top_share = view.work_area.sizes()[0] / sum(view.work_area.sizes())
    assert shares["video-width"] == pytest.approx(video_share, abs=0.01)
    assert shares["top-row"] == pytest.approx(top_share, abs=0.01)
    click(video_button(window))
    qtbot.waitUntil(lambda: not video_panel(window).isVisible(), timeout=3000)
    assert view.stage.isVisible() and view.multitrack.view.isVisible()
    click(video_button(window))
    qtbot.waitUntil(video_panel(window).isVisible, timeout=3000)
    QApplication.processEvents()
    assert row.sizes()[1] / sum(row.sizes()) == pytest.approx(video_share, abs=0.02)
    view.show_all_parts()
    qtbot.waitUntil(lambda: not view.stage.isVisible(), timeout=3000)
    qtbot.waitUntil(lambda: row.height() == view.work_area.height(), timeout=3000)
    assert view.multitrack.view.height() == row.height()
    window.show_library()
    open_work(qtbot, window, video_work)
    open_guitar(qtbot, window)
    QApplication.processEvents()
    assert row.sizes()[1] / sum(row.sizes()) == pytest.approx(video_share, abs=0.02)
    sizes = view.work_area.sizes()
    assert sizes[0] / sum(sizes) == pytest.approx(top_share, abs=0.02)


def test_a_work_without_video_shows_no_panel(qtbot, window, audio_work):
    open_work(qtbot, window, audio_work)
    view = window.work_view
    assert not view.has_video
    assert not video_panel(window).isVisible()
    messages = []
    view.message_posted.connect(messages.append)
    click(video_button(window))
    assert messages == ["This work has no video"]
    assert not video_panel(window).isVisible()
    open_guitar(qtbot, window)
    assert not video_panel(window).isVisible()


def test_full_screen_from_the_multitrack_shows_the_video_alone(qtbot, window, video_work):
    open_work_showing_video(qtbot, window, video_work)
    view = window.work_view
    enter_fullscreen(qtbot, window)
    panel = video_panel(window)
    assert panel.isVisible()
    assert not view.multitrack.view.isVisible() and view.work_area.isVisible()
    assert not view.stage.isVisible() and panel.overlay_stage is None
    assert not view.sidebar.isVisible()
    assert view.fullscreen_controls.isVisible() and view.transport.parent() is view.fullscreen_controls
    assert not view.fullscreen_bar.overlay_button.isChecked()
    assert panel.height() >= window.height() - 2
    leave_fullscreen(qtbot, window)
    assert view.multitrack.view.isVisible() and panel.isVisible()
    assert not view.fullscreen_controls.isVisible()
    assert view.transport.parent() is not view.fullscreen_controls and view.transport.isVisible()


def test_full_screen_from_a_viewer_puts_the_viewer_over_the_video(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    panel = video_panel(window)
    assert is_over_video(window)
    assert view.fullscreen_bar.overlay_button.isChecked()
    assert not view.multitrack.view.isVisible()
    stage_top = view.stage.geometry().top()
    assert stage_top > panel.height() // 2
    leave_fullscreen(qtbot, window)
    assert view.stage.parent() is not panel and panel.overlay_stage is None
    assert view.stage.isVisible() and view.multitrack.view.isVisible() and view.requested_part_track == "guitar"


def test_the_viewer_chip_turns_the_overlay_off_and_on(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    chip = view.fullscreen_bar.overlay_button
    click(chip)
    assert not chip.isChecked() and not view.stage.isVisible() and video_panel(window).overlay_stage is None
    click(chip)
    assert chip.isChecked() and is_over_video(window)


def test_the_viewer_chip_opens_the_part_from_the_multitrack(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    enter_fullscreen(qtbot, window)
    click(view.fullscreen_bar.overlay_button)
    qtbot.waitUntil(lambda: is_over_video(window), timeout=3000)
    assert view.fullscreen_bar.overlay_button.isChecked() and view.is_part_open()


def test_the_part_viewer_and_view_as_chips_open_their_menus_over_the_video(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    bar = view.fullscreen_bar
    slots = view.stage_slots
    for button, menu in ((bar.part_button, slots.part_menu), (bar.viewer_button, slots.viewer_menu),
                         (bar.read_as_button, slots.read_as_menu)):
        assert button.isVisible(), button.text()
        click(button)
        qtbot.waitUntil(menu.isVisible, timeout=3000)
        assert is_over_video(window)
        menu.hide()


def test_choosing_a_viewer_from_the_bar_keeps_it_over_the_video(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    current = view.stage.slots[0].viewer
    click(view.fullscreen_bar.viewer_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    action = next(action for action in menu.actions()
                  if action.isEnabled() and action.isVisible() and not action.isSeparator() and action.menu() is None
                  and action.data() not in (None, current))
    click(menu, menu.actionGeometry(action).center())
    qtbot.waitUntil(lambda: view.stage.slots[0].viewer != current, timeout=3000)
    assert is_over_video(window)


def test_the_floating_keyboard_chip_turns_it_on_and_restores_the_placement(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    view.set_keyboard_placement(KEYBOARD_BELOW)
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    chip = view.fullscreen_bar.floating_button
    click(chip)
    assert chip.isChecked() and view.settings.fullscreen_keyboard == KEYBOARD_FLOATING
    assert view.stage.floating_keyboard.isVisible()
    click(chip)
    assert not chip.isChecked() and view.settings.fullscreen_keyboard == KEYBOARD_BELOW
    assert not view.stage.floating_keyboard.isVisible()


def choose_viewer_from_the_bar(qtbot, window, viewer: str) -> None:
    view = window.work_view
    click(view.fullscreen_bar.viewer_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    action = next(action for action in menu.actions() if action.data() == viewer and action.isEnabled())
    click(menu, menu.actionGeometry(action).center())
    qtbot.waitUntil(lambda: view.stage.slots[0].viewer == viewer, timeout=3000)
    # A closed menu gives the keyboard back to its window on a desktop; the offscreen platform of macOS leaves no
    # window active instead, and the window's shortcuts (Esc) would then reach nothing.
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QApplication.processEvents()


def floating_and_overlay_rects(window) -> tuple[QRect, QRect]:
    stage = window.work_view.stage
    return stage.floating_keyboard.geometry(), stage.geometry()


def drag(widget, offset: QPoint) -> None:
    """Drags from the middle of the widget by `offset`, with the button held during the move."""
    start = widget.rect().center()
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    end = start + offset
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(widget.mapToGlobal(end)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, move)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def test_the_floating_keyboard_shows_above_a_viewer_without_a_keyboard(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    assert view.settings.fullscreen_keyboard == KEYBOARD_FLOATING
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    assert is_over_video(window)
    assert view.fullscreen_bar.floating_button.isChecked() and view.stage.floating_keyboard.isVisible()
    floating, overlay = floating_and_overlay_rects(window)
    assert not floating.intersects(overlay) and floating.bottom() < overlay.top()
    drag(view.stage.floating_keyboard, QPoint(0, video_panel(window).height()))
    floating, overlay = floating_and_overlay_rects(window)
    assert not floating.intersects(overlay)


@pytest.mark.parametrize("viewer", [PIANO_VIEWER, ROLL_VIEWER])
def test_the_floating_keyboard_starts_off_over_a_viewer_with_its_own_keyboard(qtbot, window, video_work, viewer):
    open_work(qtbot, window, video_work)
    view = window.work_view
    open_guitar(qtbot, window)
    enter_fullscreen(qtbot, window)
    choose_viewer_from_the_bar(qtbot, window, viewer)
    chip = view.fullscreen_bar.floating_button
    assert is_over_video(window)
    assert not chip.isChecked() and not view.stage.floating_keyboard.isVisible()
    assert view.settings.fullscreen_keyboard == KEYBOARD_FLOATING
    assert view.transport.keyboard_placement == KEYBOARD_HIDDEN
    click(chip)
    assert chip.isChecked() and view.stage.floating_keyboard.isVisible()
    assert view.transport.keyboard_placement == KEYBOARD_FLOATING
    floating, overlay = floating_and_overlay_rects(window)
    assert not floating.intersects(overlay)
    leave_fullscreen(qtbot, window)
    enter_fullscreen(qtbot, window)
    assert not chip.isChecked() and not view.stage.floating_keyboard.isVisible()


def test_the_video_stays_in_sync_with_the_mixer_after_each_move(qtbot, window, video_work):
    open_work(qtbot, window, video_work)
    view = window.work_view
    controller = view.controller
    video, player = view.video, controller.player
    click(view.transport.play_button)
    qtbot.waitUntil(lambda: controller.clock.is_playing, timeout=5000)
    qtbot.waitUntil(lambda: (player.time_pos or 0.0) > 0.5, timeout=8000)

    def assert_in_sync() -> None:
        QApplication.processEvents()
        assert view.video is video and controller.player is player and video.parent() is video_panel(window)
        assert controller.clock.is_playing and not player.pause
        qtbot.waitUntil(lambda: abs(player.time_pos - controller.clock.now()) < SYNC_TOLERANCE_SECONDS,
                        timeout=2000)

    assert_in_sync()
    click(video_button(window))
    assert_in_sync()
    click(video_button(window))
    assert_in_sync()
    enter_fullscreen(qtbot, window)
    assert_in_sync()
    click(view.fullscreen_bar.overlay_button)
    qtbot.waitUntil(lambda: is_over_video(window), timeout=3000)
    assert_in_sync()
    click(view.fullscreen_bar.overlay_button)
    assert_in_sync()
    leave_fullscreen(qtbot, window)
    assert_in_sync()
    assert view.is_part_open()
    enter_fullscreen(qtbot, window)
    assert is_over_video(window)
    assert_in_sync()
    leave_fullscreen(qtbot, window)
    assert_in_sync()
