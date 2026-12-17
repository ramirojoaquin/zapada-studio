"""Interacting with the drum kit with real clicks: S and M of a row and the Upcoming group change only what they own.
Nothing refits or moves the viewer (its geometry and the rows are the same before, during and after) and each click
returns within a frame-sized time (the timing is its own `realtime` test: it measures the machine)."""
from __future__ import annotations

import os
import time

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QRect
from PySide6.QtWidgets import QApplication, QWidget
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, english, open_band_work, window  # noqa: F401
from test_stage_e2e import open_lane_part
from ui_clicks import reveal

from zapada.app.viewers.approach_cues import UPCOMING, CueMode
from zapada.app.viewers.viewer_catalog import DRUM_VIEWER
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import track_notes_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

FRAME_SECONDS = 0.033
PIECE_PITCHES = (36, 38, 42, 46, 49, 45, 48, 50)
GEOMETRY_EVENTS = {QEvent.Type.Resize, QEvent.Type.Move}


def dense_kit_notes() -> list[dict]:
    """4 minutes of 16ths at 120 beats per minute over the pieces of the kit."""
    step = 0.125
    return [{"pitch": PIECE_PITCHES[index % len(PIECE_PITCHES)], "start": index * step, "end": index * step + 0.05,
             "velocity": 100, "hand": None} for index in range(int(240 / step))]


class GeometryWatch(QObject):
    """Records every resize or move of the stage and its shown widgets while a click is handled; with `ignored`, not
    those of the widgets inside it (a bar that places its own controls).

    A hidden widget is not recorded: it cannot move on screen. Qt still sends it the geometry it was given while hidden
    (its pending move and resize) whenever a widget with a graphics effect is painted, as the fading toasts are:
    `QWidget::render` of the effect's source delivers the pending events of every widget in the window, so the hidden
    viewer panes received theirs during whichever click came after a toast appeared."""

    def __init__(self, area, ignored: QWidget | None = None) -> None:
        super().__init__()
        self.area = area
        self.ignored = ignored
        self.events: list[str] = []

    def eventFilter(self, watched, event) -> bool:
        is_inside = isinstance(watched, QWidget) and (watched is self.area or self.area.isAncestorOf(watched))
        if self.ignored is not None and is_inside and self.ignored.isAncestorOf(watched):
            return False
        if is_inside and event.type() in GEOMETRY_EVENTS and watched.isVisible():
            self.events.append(describe_geometry_event(watched, event))
        return False


def describe_geometry_event(widget: QWidget, event) -> str:
    """Which widget moved or resized (the viewer of a pane), from where to where: a failure explains itself."""
    name = type(widget).__name__
    viewer = getattr(widget, "viewer", None)
    if isinstance(viewer, str):
        name = f"{name}[{viewer}]"
    if event.type() == QEvent.Type.Move:
        change = f"{event.oldPos().toTuple()}->{event.pos().toTuple()}"
    else:
        change = f"{event.oldSize().toTuple()}->{event.size().toTuple()}"
    return f"{name}:{event.type().name} {change}"


def layout_of(drums) -> tuple:
    headers = drums.row_headers
    return (drums.geometry(), headers.geometry(), drums.kit_width(), tuple(drums.shown_lanes()),
            tuple(drums.lane_rect(lane) for lane in drums.shown_lanes()),
            tuple(QRect(row.rect.toRect()) for row in headers.rows))


def timed_click(widget) -> float:
    """What the click itself costs on the interface thread, with the repaint of the one before already served."""
    QApplication.processEvents()
    started = time.perf_counter()
    click(widget)
    return time.perf_counter() - started


def open_settled_kit(qtbot, window, band_work):
    """The drum kit open on a dense work, with the first layout of the viewer finished.

    The bar of a freshly opened viewer finishes its first layout in a posted event, which moves the viewer by a
    couple of pixels once: the baseline is taken at the geometry the viewer settles on, not while it is still moving."""
    write_notes_file(track_notes_file(WorkPaths(band_work), "drums"), "track-drums", dense_kit_notes(), [])
    open_band_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    drums = stage.drums
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("drum-kit",) and len(drums.hits) > 1000, timeout=30000)
    headers = drums.row_headers
    qtbot.waitUntil(lambda: headers.isVisible() and headers.solo_button("snare").isEnabled(), timeout=15000)
    window.work_view.controller.seek(30.0)
    size = None
    while drums.size() != size:
        size = drums.size()
        QApplication.processEvents()
    return stage, drums, headers


def test_solo_mute_and_upcoming_change_only_what_they_own_without_moving_the_viewer(qtbot, window, band_work):
    stage, drums, headers = open_settled_kit(qtbot, window, band_work)
    before = layout_of(drums)
    watch = GeometryWatch(stage)
    QApplication.instance().installEventFilter(watch)
    try:
        for button in (headers.solo_button("snare"), headers.mute_button("snare"), headers.solo_button("snare"),
                       headers.mute_button("snare")):
            watch.events.clear()
            QApplication.processEvents()
            click(button)
            assert layout_of(drums) == before
            QApplication.processEvents()
            assert layout_of(drums) == before
            assert not watch.events, watch.events
    finally:
        QApplication.instance().removeEventFilter(watch)
    group = stage.upcoming_controls["drum-kit"]
    reveal(group.choice)
    for mode in (CueMode.OFF, CueMode.RING, CueMode.FADE, CueMode.RING):
        reveal(group.choice)
        click(group.choice.button(mode.value))
        assert UPCOMING.cue == mode
    QApplication.processEvents()
    assert layout_of(drums) == before


def test_the_viewer_bar_fits_itself_again_without_moving_the_viewer(qtbot, window, band_work):
    """A bar that fits itself again (a file the work view reloads, a part, the language) tries its levels and layouts
    out of sight: the canvas below it, the pane and the stage never take the sizes it tries, only the one it keeps."""
    stage, drums, _headers = open_settled_kit(qtbot, window, band_work)
    bar = stage.panes[DRUM_VIEWER].bar
    before = layout_of(drums)
    watch = GeometryWatch(stage, ignored=bar)
    QApplication.instance().installEventFilter(watch)
    try:
        bar.refresh_compact_minimum()
        assert not watch.events, watch.events
        QApplication.processEvents()
        assert not watch.events, watch.events
    finally:
        QApplication.instance().removeEventFilter(watch)
    assert layout_of(drums) == before


def test_the_file_poll_reads_again_only_what_changed_after_the_kit_opened(qtbot, window, band_work):
    """The notes the drum kit read when it opened are watched from how they were then: the poll of the work's files
    (every 2 seconds) does not take them for a change, so it reads and refits nothing while the person uses the kit.
    A notes file that changes afterwards is read again."""
    stage, drums, _headers = open_settled_kit(qtbot, window, band_work)
    view = window.work_view
    watch = GeometryWatch(stage)
    QApplication.instance().installEventFilter(watch)
    try:
        view.poll_timer.timeout.emit()
        QApplication.processEvents()
        assert not watch.events, watch.events
    finally:
        QApplication.instance().removeEventFilter(watch)

    shown = len(drums.hits)
    notes_file = track_notes_file(WorkPaths(band_work), "drums")
    write_notes_file(notes_file, "track-drums", dense_kit_notes()[:500], [])
    later = notes_file.stat().st_mtime + 2
    os.utime(notes_file, (later, later))
    view.poll_timer.timeout.emit()
    qtbot.waitUntil(lambda: 0 < len(drums.hits) < shown, timeout=15000)


@pytest.mark.realtime
def test_solo_mute_and_upcoming_clicks_return_within_a_frame(qtbot, window, band_work):
    stage, _drums, headers = open_settled_kit(qtbot, window, band_work)
    for button in (headers.solo_button("snare"), headers.mute_button("snare"), headers.solo_button("snare"),
                   headers.mute_button("snare")):
        seconds = timed_click(button)
        assert seconds < FRAME_SECONDS, (button, seconds)
    group = stage.upcoming_controls["drum-kit"]
    reveal(group.choice)
    for mode in (CueMode.OFF, CueMode.RING, CueMode.FADE, CueMode.RING):
        reveal(group.choice)
        assert timed_click(group.choice.button(mode.value)) < FRAME_SECONDS / 2, mode


def test_the_cue_window_setting_moves_the_cue_in_the_drum_kit(qtbot, window, band_work):
    write_notes_file(track_notes_file(WorkPaths(band_work), "drums"), "track-drums",
                     [{"pitch": 38, "start": 2.0, "end": 2.1, "velocity": 100, "hand": None}], [])
    open_band_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    drums = stage.drums
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("drum-kit",) and len(drums.hits) == 1, timeout=30000)
    group = stage.upcoming_controls["drum-kit"]
    reveal(group.slider)
    from test_song_viewers_e2e import scene_image

    # The bar of a freshly opened viewer finishes its first layout in a posted event, which moves the viewer by a
    # couple of pixels once: compare the cue at the geometry the viewer settles on, not while it is still moving.
    size = None
    while drums.size() != size:
        size = drums.size()
        QApplication.processEvents()

    controller = window.work_view.controller
    controller.seek(1.2)
    quiet = scene_image(drums)
    assert UPCOMING.seconds == 0.5
    # 0.8 s before the hit: outside the default window, inside a window of 1 s, outside one of 0.75 s.
    group.slider.setValue(4)
    assert UPCOMING.seconds == 1.0
    controller.seek(1.2)
    assert scene_image(drums) != quiet
    click(group.slider, QPoint(2, group.slider.height() // 2))
    assert UPCOMING.seconds == 0.75
    controller.seek(1.2)
    assert drums.size() == size
    assert scene_image(drums) == quiet
