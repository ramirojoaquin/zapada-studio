"""Mixer end to end with real clicks: open by button, palette and shortcut, divider,
maximize and restore, each strip control (M, S, fader, pan, Open, Play along) synchronized in both directions
with the lane, the master with the transport volume, what is saved in view.json and the meters with the real player
(mpv with ao=null)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_curation_palette_e2e import run_from_palette
from test_mix_ui_e2e import click, press_shortcut, right_click
from test_multitrack_e2e import (  # noqa: F401
    band_work,
    english,
    header,
    is_muted,
    is_soloed,
    multitrack,
    open_band_work,
    state,
    window,
)

from zapada.works.view_state import VIEW_FILE_NAME, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
CONTROL_ALT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier


def dock(window):
    return window.work_view.multitrack.dock


def strip(window, track: str):
    return dock(window).strips[track]


def saved_view(root: Path):
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME)


def open_mixer(qtbot, window) -> None:
    click(multitrack(window).mixer_chip)
    qtbot.waitUntil(dock(window).isVisible, timeout=3000)
    QApplication.processEvents()


def fader_point(fader, percent: int) -> QPoint:
    return QPoint(fader.GROOVE_X, fader._y_of(percent))


def pan_point(pan, percent: int) -> QPoint:
    return QPoint(round(pan._x_of(percent)), pan.height() // 2)


def drag(widget, start: QPoint, end: QPoint) -> None:
    QTest.mousePress(widget, LEFT, NO_MODIFIER, start)
    QTest.mouseMove(widget, end)
    QTest.mouseRelease(widget, LEFT, NO_MODIFIER, end)


def double_click(widget, point: QPoint) -> None:
    QTest.mouseDClick(widget, LEFT, NO_MODIFIER, point)


def resize_dock(window, height: int) -> None:
    splitter = window.work_view.center_splitter
    total = splitter.height()
    splitter.setSizes([total - height, height])
    splitter.splitterMoved.emit(total - height, 1)
    QApplication.processEvents()


def test_the_mixer_opens_by_button_palette_and_shortcut_and_has_a_strip_per_lane(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    lanes = multitrack(window)
    assert not dock(window).isVisible() and not lanes.mixer_chip.isChecked()
    open_mixer(qtbot, window)
    # A family lane (Vocals split into its children) has no strip: the dock keeps one strip per child.
    assert lanes.mixer_chip.isChecked()
    assert list(dock(window).strips) == [lane.track for lane in lanes.canvas.lanes if not lane.is_family]
    assert [lane.track for lane in lanes.canvas.lanes if lane.is_family] == [
        "vocals", "kick", "snare", "toms", "hi_hat", "ride", "crash"]
    click(lanes.mixer_chip)
    assert not dock(window).isVisible()
    run_from_palette(window, "mixer", "Show or hide the mixer")
    qtbot.waitUntil(dock(window).isVisible, timeout=3000)
    assert lanes.mixer_chip.isChecked()
    qtbot.wait(300)
    press_shortcut(window, Qt.Key.Key_M, CONTROL_ALT)
    qtbot.waitUntil(lambda: not dock(window).isVisible(), timeout=3000)
    assert not lanes.mixer_chip.isChecked()
    press_shortcut(window, Qt.Key.Key_M, CONTROL_ALT)
    qtbot.waitUntil(dock(window).isVisible, timeout=3000)
    click(dock(window).close_button)
    assert not dock(window).isVisible() and not lanes.mixer_chip.isChecked()


def test_the_strips_keep_the_lane_order_and_a_narrow_width(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    assert list(dock(window).strips) == [lane.track for lane in window.work_view.multitrack.lanes]
    assert strip(window, "piano").isVisible() and strip(window, "piano").width() <= 90


def test_the_splitter_resizes_the_dock_and_maximize_and_restore_fill_the_work_area(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    open_mixer(qtbot, window)
    before = dock(window).height()
    resize_dock(window, before + 120)
    assert dock(window).height() > before and view.view_settings.mixer_height == dock(window).height()
    click(dock(window).maximize_button)
    assert not view.work_area.isVisible() and dock(window).isVisible() and dock(window).is_maximized()
    qtbot.waitUntil(lambda: saved_view(root).is_mixer_maximized, timeout=3000)
    click(dock(window).maximize_button)
    assert view.work_area.isVisible() and not dock(window).is_maximized()
    run_from_palette(window, "maximize", "Mixer: maximize or restore")
    assert not view.work_area.isVisible()
    run_from_palette(window, "maximize", "Mixer: maximize or restore")
    assert view.work_area.isVisible() and dock(window).isVisible()


def test_mute_and_solo_on_the_strip_and_the_lane_stay_in_sync_both_ways(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "bass")
    click(tile.mute_button)
    assert is_muted(window, "bass") and header(window, "bass").mute_button.isChecked()
    click(header(window, "bass").mute_button)
    assert not is_muted(window, "bass") and not tile.mute_button.isChecked()
    click(tile.solo_button)
    assert is_soloed(window, "bass") and header(window, "bass").solo_button.isChecked()
    click(header(window, "bass").solo_button)
    assert not is_soloed(window, "bass") and not tile.solo_button.isChecked()


def test_the_strip_fader_drags_resets_and_follows_the_lane_volume(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "guitar")
    drag(tile.fader, fader_point(tile.fader, 100), fader_point(tile.fader, 50))
    assert abs(state(window).tracks["guitar"].volume_percent - 50) <= 2
    assert header(window, "guitar").volume.slider.value() == round(state(window).tracks["guitar"].volume_percent)
    header(window, "guitar").volume.slider.setValue(30)
    assert tile.fader.value() == 30
    double_click(tile.fader, fader_point(tile.fader, 30))
    assert tile.fader.value() == 100 and header(window, "guitar").volume.slider.value() == 100
    drag(tile.fader, fader_point(tile.fader, 100), fader_point(tile.fader, 60))
    right_click(tile.fader)
    assert tile.fader.value() == 100
    assert "guitar" not in state(window).tracks or state(window).tracks["guitar"].volume_percent == 100


def test_the_strip_pan_drags_resets_and_follows_the_lane_pan(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "piano")
    drag(tile.pan, pan_point(tile.pan, 0), pan_point(tile.pan, -60))
    assert state(window).tracks["piano"].pan_percent < -50
    assert header(window, "piano").pan.value() == state(window).tracks["piano"].pan_percent
    assert tile.pan_label.text().startswith("L")
    double_click(tile.pan, pan_point(tile.pan, -60))
    assert tile.pan.value() == 0 and tile.pan_label.text() == "C" and header(window, "piano").pan.value() == 0
    lane_pan = header(window, "piano").pan
    drag(lane_pan, pan_point(lane_pan, 0), pan_point(lane_pan, 40))
    assert tile.pan.value() > 30 and tile.pan_label.text().startswith("R")
    right_click(tile.pan)
    saved = state(window).tracks.get("piano")
    assert tile.pan.value() == 0
    assert saved is None or saved.pan_percent == 0
    right_click(lane_pan)
    assert lane_pan.value() == 0


def test_pan_is_one_undo_step_and_restores_the_strip(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "piano")
    drag(tile.pan, pan_point(tile.pan, 0), pan_point(tile.pan, 50))
    assert state(window).tracks["piano"].pan_percent > 40
    press_shortcut(window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: tile.pan.value() == 0, timeout=3000)


def test_play_along_and_open_on_the_strip_act_like_the_lane_buttons(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    open_mixer(qtbot, window)
    tile = strip(window, "bass")
    click(tile.mine_button)
    assert state(window).your_part.track == "bass" and header(window, "bass").mine_switch.isChecked()
    click(tile.open_button)
    assert view.requested_part_track == "bass" and dock(window).isVisible()
    assert view.stage.isVisible()


def test_the_master_fader_and_the_transport_volume_move_together(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    slider = window.work_view.transport.volume.slider
    master = dock(window).master.fader
    assert master.value() == slider.value()
    drag(master, fader_point(master, 100), fader_point(master, 70))
    assert slider.value() == master.value() and slider.value() < 100
    slider.setValue(40)
    assert master.value() == 40
    double_click(master, fader_point(master, 40))
    assert slider.value() == 100 and master.value() == 100


def test_the_mixer_state_survives_closing_and_reopening_the_work(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    open_mixer(qtbot, window)
    resize_dock(window, 350)
    height = dock(window).height()
    qtbot.waitUntil(lambda: saved_view(root).mixer_height == height, timeout=3000)
    assert saved_view(root).is_mixer_open and not saved_view(root).is_mixer_maximized
    window.show_library()
    open_band_work(qtbot, window, root)
    assert dock(window).isVisible() and multitrack(window).mixer_chip.isChecked()
    assert abs(dock(window).height() - height) <= 4
    click(dock(window).maximize_button)
    window.show_library()
    open_band_work(qtbot, window, root)
    assert dock(window).is_maximized() and not window.work_view.work_area.isVisible()


def test_the_meters_move_while_playing_and_stop_when_paused(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    guitar = strip(window, "guitar")
    drag(guitar.fader, fader_point(guitar.fader, 100), fader_point(guitar.fader, 80))
    qtbot.waitUntil(lambda: not window.work_view.controller.is_original_active(), timeout=5000)
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: window.work_view.controller.clock.is_playing, timeout=5000)
    tile = strip(window, "bass")
    qtbot.waitUntil(lambda: max(tile.meter.shown()) > 0.0, timeout=8000)
    qtbot.waitUntil(lambda: max(dock(window).master.meter.shown()) > 0.0, timeout=8000)
    assert max(header(window, "bass").meter.shown()) > 0.0
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: not window.work_view.controller.clock.is_playing, timeout=5000)
    qtbot.waitUntil(lambda: max(tile.meter.shown()) < 0.05, timeout=5000)


def test_open_on_a_strip_with_the_mixer_maximized_shows_the_part_viewer(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    open_mixer(qtbot, window)
    click(dock(window).maximize_button)
    assert dock(window).is_maximized() and not view.work_area.isVisible()
    click(strip(window, "bass").open_button)
    assert view.requested_part_track == "bass"
    assert view.work_area.isVisible() and view.stage.isVisible()
    assert dock(window).isVisible() and not dock(window).is_maximized()


def test_zero_levels_while_playing_decay_softly_and_only_the_stop_signal_resets_the_meters(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    player = window.work_view.multitrack.mix.player
    tile = strip(window, "bass")
    tracks = list(dock(window).strips)
    player.track_stereo_levels_changed.emit({name: (0.9, 0.9) for name in tracks})
    player.master_levels_changed.emit((0.9, 0.9))
    assert max(tile.meter.shown()) > 0.5 and max(dock(window).master.meter.shown()) > 0.5
    player.track_stereo_levels_changed.emit({name: (0.0, 0.0) for name in tracks})
    player.master_levels_changed.emit((0.0, 0.0))
    assert max(tile.meter.shown()) > 0.5 and max(dock(window).master.meter.shown()) > 0.5
    assert max(header(window, "bass").meter.shown()) > 0.5
    player.levels_cleared.emit()
    assert max(tile.meter.shown()) == 0.0 and max(dock(window).master.meter.shown()) == 0.0
    assert max(header(window, "bass").meter.shown()) == 0.0


def test_the_strip_fader_stays_disabled_while_muted_like_the_lane_slider(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "bass")
    click(tile.mute_button)
    assert not tile.fader.isEnabled() and not header(window, "bass").volume.slider.isEnabled()
    window.work_view.multitrack._on_mix_state_changed(state(window))
    assert not tile.fader.isEnabled() and not header(window, "bass").volume.slider.isEnabled()
    click(tile.mute_button)
    assert tile.fader.isEnabled() and header(window, "bass").volume.slider.isEnabled()


def test_a_transcription_state_change_refreshes_the_strip_tooltip(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    section = window.work_view.multitrack
    content = section.contents["bass"]
    content.title = lambda: "Renamed bass"
    content.transcription = None
    section.stage_slots.lane_transcription = lambda part: "refresh-me"
    section.refresh_transcriptions()
    assert strip(window, "bass").name_label.toolTip().startswith("Renamed bass")


def test_the_strip_fader_reaches_the_quiet_zone_below_minus_40_db(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "guitar")
    drag(tile.fader, fader_point(tile.fader, 100), QPoint(tile.fader.GROOVE_X, tile.fader.height() - 20))
    volume = state(window).tracks["guitar"].volume_percent
    assert 0 < volume < 1.0
    assert tile.fader.value() == volume


def test_the_master_levels_signal_is_connected_to_a_bound_method_of_the_dock(qtbot, window, band_work):
    """A bound method lets Qt disconnect when the dock is destroyed; a lambda without a receiver survives and fails."""
    open_band_work(qtbot, window, band_work)
    player = window.work_view.multitrack.mix.player
    player.master_levels_changed.emit((0.5, 0.5))
    assert max(dock(window).master.meter.shown()) > 0.0
    assert player.master_levels_changed.disconnect(dock(window).set_master_levels)
    player.master_levels_changed.emit((0.9, 0.9))
    assert max(dock(window).master.meter.shown()) < 0.9


def test_dragging_the_splitter_handle_with_the_mouse_resizes_the_dock(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    open_mixer(qtbot, window)
    handle = view.center_splitter.handle(1)
    before = dock(window).height()
    middle = handle.rect().center()
    QTest.mousePress(handle, LEFT, NO_MODIFIER, middle)
    QTest.mouseMove(handle, middle - QPoint(0, 60))
    QTest.mouseRelease(handle, LEFT, NO_MODIFIER, middle - QPoint(0, 60))
    QApplication.processEvents()
    assert dock(window).height() > before + 30
    assert view.view_settings.mixer_height == dock(window).height()


def test_a_click_on_the_meter_turns_off_the_clip_light_and_right_click_does_too(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    meter = strip(window, "bass").meter
    meter.set_levels(1.0, 1.0)
    assert meter.is_clipping
    click(meter)
    assert not meter.is_clipping
    meter.set_levels(1.0, 1.0)
    assert meter.is_clipping
    right_click(meter)
    assert not meter.is_clipping


def test_right_click_on_the_mixer_chip_and_on_maximize_restores_their_defaults(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    open_mixer(qtbot, window)
    click(dock(window).maximize_button)
    assert dock(window).is_maximized()
    right_click(dock(window).maximize_button)
    assert not dock(window).is_maximized() and view.work_area.isVisible() and dock(window).isVisible()
    right_click(multitrack(window).mixer_chip)
    assert not dock(window).isVisible() and not multitrack(window).mixer_chip.isChecked()


def test_yo_toco_turns_off_from_the_strip_and_the_lane_follows(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "bass")
    click(tile.mine_button)
    assert header(window, "bass").mine_switch.isChecked() and state(window).is_your_part_enabled
    click(tile.mine_button)
    assert not header(window, "bass").mine_switch.isChecked() and not state(window).is_your_part_enabled
    assert not tile.mine_button.isChecked()


def test_the_wheel_scrolls_the_strips_horizontally_when_they_do_not_fit(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    area = dock(window).scroll_area
    bar = area.horizontalScrollBar()
    area.setMaximumWidth(2 * 78)
    qtbot.waitUntil(lambda: bar.maximum() > 0, timeout=3000)
    assert bar.value() == 0
    point = QPointF(area.viewport().rect().center())
    wheel = QWheelEvent(point, area.viewport().mapToGlobal(point), QPoint(0, 0), QPoint(0, -120),
                        Qt.MouseButton.NoButton, NO_MODIFIER, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(area.viewport(), wheel)
    qtbot.waitUntil(lambda: bar.value() > 0, timeout=3000)
    after_vertical = bar.value()
    horizontal = QWheelEvent(point, area.viewport().mapToGlobal(point), QPoint(0, 0), QPoint(-120, 0),
                             Qt.MouseButton.NoButton, NO_MODIFIER, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(area.viewport(), horizontal)
    qtbot.waitUntil(lambda: bar.value() != after_vertical, timeout=3000)


def test_the_meters_move_with_the_original_recording_playing(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    controller = window.work_view.controller
    qtbot.waitUntil(lambda: all(content.peaks is not None for content in window.work_view.multitrack.contents.values()),
                    timeout=8000)
    assert controller.is_original_active()
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: controller.clock.is_playing, timeout=5000)
    assert controller.is_original_active()
    qtbot.waitUntil(lambda: controller.is_mix_sounding, timeout=5000)
    tile = strip(window, "bass")
    qtbot.waitUntil(lambda: max(tile.meter.shown()) > 0.0, timeout=8000)
    qtbot.waitUntil(lambda: max(dock(window).master.meter.shown()) > 0.0, timeout=8000)
    assert max(header(window, "bass").meter.shown()) > 0.0
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: not controller.clock.is_playing, timeout=5000)
    qtbot.waitUntil(lambda: max(tile.meter.shown()) == 0.0, timeout=5000)


def lane_bottom_in_work_area(window) -> int:
    view = window.work_view.multitrack.view
    return view.mapTo(window.work_view.work_area, view.rect().bottomLeft()).y() + 1


@pytest.mark.parametrize("is_mixer_open", [False, True])
def test_a_part_open_leaves_no_black_gap_under_the_compact_lanes(qtbot, window, band_work, is_mixer_open):
    work_file = WorkPaths(band_work).work_file
    document = json.loads(work_file.read_text(encoding="utf-8"))
    work_file.write_text(json.dumps({**document, "kind": "audio"}), encoding="utf-8")
    open_band_work(qtbot, window, band_work)
    work_view = window.work_view
    if is_mixer_open:
        open_mixer(qtbot, window)
    click(header(window, "bass").open_button)
    qtbot.waitUntil(lambda: work_view.stage.isVisible() and work_view.requested_part_track == "bass", timeout=5000)
    QApplication.processEvents()
    view = work_view.multitrack.view
    assert view.height() == view.strip_height()
    stage = work_view.stage
    assert not stage.video_frame.isVisible()
    first_viewer_top = min(pane.mapTo(work_view.work_area, pane.rect().topLeft()).y()
                           for pane in stage.panes.values() if pane.isVisible())
    # Only the handle between the top row and the viewers separates them.
    assert first_viewer_top - lane_bottom_in_work_area(window) <= work_view.work_area.handleWidth() + 1
    work_view.show_all_parts()
    qtbot.waitUntil(lambda: not work_view.is_part_open(), timeout=5000)
    # A work without video has no video panel, with or without a part open.
    assert stage.is_video_collapsed and not stage.video_frame.isVisible()


def test_a_part_open_in_a_work_with_video_keeps_the_video_frame(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    work_view = window.work_view
    assert work_view.has_video and not work_view.stage.video_frame.isVisible()
    # A work opens with the video hidden: the header's video switch shows it, as the person does.
    click(window.header.part_buttons[0])
    qtbot.waitUntil(work_view.stage.video_frame.isVisible, timeout=3000)
    click(header(window, "bass").open_button)
    qtbot.waitUntil(lambda: work_view.stage.isVisible() and work_view.requested_part_track == "bass", timeout=5000)
    assert work_view.stage.video_frame.isVisible()


def test_the_fader_handle_at_0_db_leaves_the_scale_readable(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    for fader in (strip(window, "bass").fader, dock(window).master.fader):
        assert fader.label_right() + fader.TICK_GAP <= fader.tick_left()
        assert fader.tick_left() + fader.TICK_LENGTH < fader.GROOVE_X - fader.HANDLE_WIDTH // 2
        fader.set_value(100)
        image = fader.grab().toImage()
        handle_left = fader.GROOVE_X - fader.HANDLE_WIDTH // 2
        background = image.pixelColor(0, 0)
        scale_pixels = [image.pixelColor(x, y) for y in range(image.height()) for x in range(0, handle_left - 1)]
        assert sum(pixel != background for pixel in scale_pixels) > 0
        top, bottom = fader._track_bounds()
        zero_row = range(max(bottom - round(bottom - top) - 6, 0), bottom - (bottom - top) + 6)
        marks = [x for x in range(fader.tick_left(), fader.tick_left() + fader.TICK_LENGTH)
                 if any(image.pixelColor(x, y) != background for y in zero_row)]
        assert len(marks) == fader.TICK_LENGTH
        text = [x for x in range(0, fader.label_right()) if any(image.pixelColor(x, y) != background for y in zero_row)]
        assert text
