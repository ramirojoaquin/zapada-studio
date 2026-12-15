"""Multitrack view with real clicks: headers (M, S, volume, Play along, Open, double click), ruler (click to go, A-B
loop by dragging), zoom, lane height, follow playhead, strip and the 4 states of the lane without notes."""
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app.mixer.lane_transcription import LaneNotes, LaneTranscription
from zapada.app.mixer.multitrack_canvas import (
    DEFAULT_LANE_HEIGHT,
    RULER_BARS_HEIGHT,
    RULER_CHORDS_HEIGHT,
    STRIP_LANE_HEIGHT,
)
from zapada.app.mixer.multitrack_lanes import LaneContent, lane_action_text, lane_state_text
from zapada.app.mixer.multitrack_view import MultitrackView
from zapada.app.ui import theme
from zapada.app.ui.gpu import COLOR0, RECT, QuadBatch, premultiplied
from zapada.app.viewers.drums.drum_viewer import DrumHits
from zapada.app.viewers.note_index import NoteIndex
from zapada.app.viewers.viewer_engine import OffscreenImages
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.track_peaks import TrackPeaks
from zapada.score.harmony import find_key
from zapada.works.multitrack import ChordSpan

DURATION = 60.0


def make_lane(track: str, drawing: str = "melodic", state: LaneNotes = LaneNotes.HAS_NOTES, fraction: float = 0.0,
              has_notes: bool = True) -> LaneContent:
    peaks = TrackPeaks(np.full(int(DURATION * 200), 0.5, dtype=np.float32), 200, 0.5)
    notes = NoteIndex([{"start": float(start), "end": float(start) + 0.4, "pitch": 60, "velocity": 80}
                       for start in range(0, 60, 2)]) if has_notes else None
    drum_hits = None
    if drawing == "drums":
        notes = None
        drum_hits = DrumHits(starts=np.arange(0.0, 60.0, 1.0), velocities=np.full(60, 90),
                             lanes=np.arange(60) % 6)
    return LaneContent(track, lambda: track.title(), lambda: "Instrument", QColor(theme.ACCENT), QIcon(), drawing,
                       40, 84, peaks=peaks, notes=notes, drum_hits=drum_hits,
                       transcription=LaneTranscription(state, fraction))


@pytest.fixture
def view(qtbot):
    clock = PlaybackClock(DURATION)
    widget = MultitrackView(clock)
    qtbot.addWidget(widget)
    widget.resize(1200, 700)
    widget.set_lanes([make_lane("vocals", "voice"), make_lane("drums", "drums"), make_lane("bass")])
    widget.set_timeline(DURATION, np.arange(0.0, 60.0, 2.0), np.arange(1, 31))
    widget.set_chords([ChordSpan(float(start), float(start) + 2, "Am") for start in range(0, 60, 2)],
                      find_key("A minor"))
    widget.show()
    QTest.qWaitForWindowExposed(widget)
    return widget


def paint(view: MultitrackView) -> None:
    """Builds the frame as the GPU would (so the drawn buttons are there for the click)."""
    view.canvas.paint_scene(QuadBatch(), OffscreenImages())


def right_click(widget) -> None:
    center = widget.rect().center()
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                     widget.mapToGlobal(center)))


def canvas_point(view: MultitrackView, time: float, y: float) -> QPoint:
    return QPoint(round(view.canvas.x_of(time)), int(y))


def test_headers_emit_mix_changes_with_real_clicks(view, qtbot):
    header = view.headers["bass"]
    with qtbot.waitSignal(view.mute_toggled) as muted:
        QTest.mouseClick(header.mute_button, Qt.MouseButton.LeftButton)
    assert muted.args == ["bass", True]
    with qtbot.waitSignal(view.solo_toggled) as soloed:
        QTest.mouseClick(header.solo_button, Qt.MouseButton.LeftButton)
    assert soloed.args == ["bass", True]
    with qtbot.waitSignal(view.mute_toggled) as reset:
        right_click(header.mute_button)
    assert reset.args == ["bass", False]
    header.apply(False, False, 50, False)
    slider = header.volume.slider
    with qtbot.waitSignal(view.volume_changed) as volume:
        QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(slider.width() - 2, slider.height() // 2))
    assert volume.args[0] == "bass" and volume.args[1] > 50
    with qtbot.waitSignal(view.volume_changed) as volume_reset:
        right_click(slider)
    assert volume_reset.args == ["bass", 100]
    with qtbot.waitSignal(view.mine_toggled) as mine:
        QTest.mouseClick(header.mine_switch, Qt.MouseButton.LeftButton)
    assert mine.args == ["bass", True]


def test_apply_shows_the_mix_without_emitting(view, qtbot):
    header = view.headers["drums"]
    with qtbot.assertNotEmitted(view.mute_toggled), qtbot.assertNotEmitted(view.mine_toggled):
        view.set_lane_mix("drums", True, False, 70, True)
    assert header.mute_button.isChecked() and header.mine_switch.isChecked()
    assert header.volume.slider.value() == 70 and not header.volume.slider.isEnabled()
    assert header.property("mine") is True


def test_open_with_the_button_double_click_on_the_header_or_on_the_lane(view, qtbot):
    header = view.headers["vocals"]
    with qtbot.waitSignal(view.open_requested) as opened:
        QTest.mouseClick(header.open_button, Qt.MouseButton.LeftButton)
    assert opened.args == ["vocals"]
    with qtbot.waitSignal(view.open_requested) as opened_header:
        QTest.mouseDClick(header, Qt.MouseButton.LeftButton, pos=QPoint(60, 10))
    assert opened_header.args == ["vocals"]
    canvas = view.canvas
    middle = canvas.lane_top(1) + canvas.row_height() / 2
    with qtbot.waitSignal(view.open_requested) as opened_lane:
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 10.0, middle))
    assert opened_lane.args == ["drums"]


def test_click_on_a_lane_selects_and_seeks_and_on_the_chord_row_goes_to_the_chord(view, qtbot):
    canvas = view.canvas
    middle = canvas.lane_top(2) + canvas.row_height() / 2
    with qtbot.waitSignal(view.seek_requested) as seek:
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 20.0, middle))
    assert abs(seek.args[0] - 20.0) < 0.2
    assert canvas.selected_track == "bass" and view.headers["bass"].property("selected") is True
    with qtbot.waitSignal(view.seek_requested) as chord_seek:
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton,
                         pos=canvas_point(view, 13.0, RULER_BARS_HEIGHT + RULER_CHORDS_HEIGHT / 2))
    assert chord_seek.args == [12.0]
    with qtbot.waitSignal(view.seek_requested) as ruler_seek:
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 31.0, RULER_BARS_HEIGHT / 2))
    assert abs(ruler_seek.args[0] - 31.0) < 0.2


def test_drag_on_the_ruler_makes_a_loop_snapped_to_bars_and_drags_its_edges(view, qtbot):
    canvas = view.canvas
    y = RULER_BARS_HEIGHT // 2
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 4.05, y))
    QTest.mouseMove(canvas, canvas_point(view, 7.0, y))
    with qtbot.waitSignal(view.loop_requested) as created:
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 9.9, y))
    assert created.args == [4.0, 10.0]
    view.set_loop((4.0, 10.0))
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 10.0, y))
    QTest.mouseMove(canvas, canvas_point(view, 12.0, y))
    with qtbot.waitSignal(view.loop_requested) as moved_end:
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=canvas_point(view, 14.0, y))
    assert moved_end.args == [4.0, 14.0]


def test_zoom_buttons_wheel_and_whole_work_reset(view, qtbot):
    canvas = view.canvas
    assert view.zoom_label.text() == "60 s"
    QTest.mouseClick(view.zoom_in_button, Qt.MouseButton.LeftButton)
    assert abs(canvas.time_view.shown_seconds() - 60.0 / 1.4) < 1e-6
    assert view.zoom_label.text() == "43 s"
    QTest.mouseClick(view.zoom_out_button, Qt.MouseButton.LeftButton)
    assert abs(canvas.time_view.shown_seconds() - 60.0) < 1e-6
    QTest.mouseClick(view.zoom_in_button, Qt.MouseButton.LeftButton)
    right_click(view.zoom_in_button)
    assert canvas.time_view.shown_seconds() == 60.0 and canvas.time_view.start == 0.0


def test_lane_height_slider_fits_at_open_and_resets_to_56(view, qtbot):
    available = view.canvas.height() - view.canvas.ruler_height()
    assert view.lane_height() == min(140, max(56, available // 3))
    view.set_lane_height(100)
    assert view.height_label.text() == "100 px" and view.headers["bass"].height() == 100
    assert view.headers["bass"].y() == 200
    slider = view.height_slider
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(2, slider.height() // 2))
    assert view.lane_height() < 100
    right_click(slider)
    assert view.lane_height() == DEFAULT_LANE_HEIGHT and view.headers["bass"].y() == 2 * DEFAULT_LANE_HEIGHT
    view.set_lane_height(45)
    assert not view.headers["bass"].volume.isVisible() and view.headers["bass"].mute_button.isVisible()


def test_follow_playhead_moves_the_window_while_playing_and_can_be_turned_off(view, qtbot):
    canvas = view.canvas
    canvas.time_view.set_seconds(10.0)
    canvas.clock.jump(30.0)
    canvas.clock.set_playing(True)
    paint(view)
    assert canvas.time_view.start <= 30.0 <= canvas.time_view.start + 10.0
    canvas.clock.set_playing(False)
    QTest.mouseClick(view.follow_chip, Qt.MouseButton.LeftButton)
    assert not view.is_following() and not canvas.is_following
    canvas.clock.jump(55.0)
    canvas.clock.set_playing(True)
    start = canvas.time_view.start
    paint(view)
    assert canvas.time_view.start == start
    canvas.clock.set_playing(False)
    right_click(view.follow_chip)
    assert view.is_following()


def test_the_4_lane_states_without_notes_and_their_buttons(view, qtbot):
    lanes = [make_lane("queued", state=LaneNotes.QUEUED, has_notes=False),
             make_lane("running", state=LaneNotes.RUNNING, fraction=0.42, has_notes=False),
             make_lane("failed", state=LaneNotes.FAILED, has_notes=False),
             make_lane("missing", state=LaneNotes.MISSING, has_notes=False)]
    view.set_lanes(lanes)
    assert [lane_state_text(lane.transcription) for lane in lanes] == [
        "Queued for transcription", "Transcribing... 42%", "Could not transcribe", "No notes yet"]
    assert [lane_action_text(lane.transcription) for lane in lanes] == ["", "", "Retry", "Transcribe"]
    paint(view)
    buttons = {track: rect for rect, track in view.canvas.button_rects() if not track.startswith("@")}
    assert set(buttons) == {"failed", "missing"}
    for track in ("failed", "missing"):
        with qtbot.waitSignal(view.transcribe_requested) as requested:
            QTest.mouseClick(view.canvas, Qt.MouseButton.LeftButton, pos=buttons[track].center().toPoint())
        assert requested.args == [track]
    assert not view.canvas.button_at(QPointF(5.0, view.canvas.lane_top(0) + 5))


def test_the_strip_shows_one_thin_row_per_lane_and_a_click_switches_part(view, qtbot):
    view.set_strip(True, "drums")
    assert not view.top_bar.isVisible()
    assert view.canvas.row_height() == STRIP_LANE_HEIGHT
    assert view.strip_height() == view.canvas.ruler_height() + 3 * STRIP_LANE_HEIGHT
    assert view.headers["drums"].property("open") is True
    assert view.headers["drums"].mute_button.isVisible()
    canvas = view.canvas
    with qtbot.waitSignal(view.open_requested) as switched:
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton,
                         pos=canvas_point(view, 5.0, canvas.lane_top(2) + STRIP_LANE_HEIGHT / 2))
    assert switched.args == ["bass"]
    with qtbot.waitSignal(view.open_requested) as switched_header:
        QTest.mouseClick(view.headers["vocals"], Qt.MouseButton.LeftButton, pos=QPoint(40, 5))
    assert switched_header.args == ["vocals"]
    view.set_strip(False)
    assert view.top_bar.isVisible() and view.headers["drums"].property("open") is False


def test_without_lanes_the_chord_row_is_hidden(view):
    view.set_lanes([])
    view.set_chords([], None)
    assert view.canvas.ruler_height() == RULER_BARS_HEIGHT and view.corner.height() == RULER_BARS_HEIGHT
    assert not view.corner_chords.isVisible()


def test_with_lanes_the_chord_and_section_rows_show_even_without_data(view):
    view.set_lanes([make_lane("bass")])
    view.set_chords([], None)
    assert view.canvas.ruler_height() > RULER_BARS_HEIGHT
    assert view.corner_chords.isVisible() and view.corner_sections.isVisible()


def test_vertical_scroll_moves_headers_with_the_lanes(view, qtbot):
    view.set_lanes([make_lane(f"track{number}") for number in range(10)])
    view.set_lane_height(100)
    assert view.scroll_bar.isVisible() and view.scroll_bar.maximum() > 0
    view.scroll_bar.setValue(150)
    assert view.canvas.scroll_y == 150.0 and view.headers["track2"].y() == 50


def test_the_ruler_draws_one_line_per_bar_and_one_cell_per_chord(view):
    """The bar lines and the chord cells go out in a batch, without losing any (the frame fits in 60 fps)."""
    batch = QuadBatch()
    view.canvas.paint_scene(batch, OffscreenImages())
    rows = batch.instances()
    colors, rects = rows[:, COLOR0], rows[:, RECT]

    def count(color: QColor, top: float, bottom: float) -> int:
        is_color = np.all(np.isclose(colors, premultiplied(color), atol=1e-4), axis=1)
        return int(np.sum(is_color & (rects[:, 1] >= top) & (rects[:, 1] < bottom)))

    assert count(theme.DOWNBEAT_COLOR, 0.0, RULER_BARS_HEIGHT) == 30
    cells = sum(count(color, RULER_BARS_HEIGHT, RULER_BARS_HEIGHT + RULER_CHORDS_HEIGHT)
                for color in (theme.CHORD_CELL, theme.CHORD_CELL_ODD, theme.CHORD_CELL_CURRENT))
    assert cells == 30


FRAME_BUDGET_MS = 1000.0 / 60.0


def test_the_frame_batch_of_every_kind_of_lane_fits_in_a_60_fps_frame(qtbot):
    """A group of 3 children, a percussion set of 6 instruments, a guitar, brass and woodwind rolls and a drum kit,
    all dense, are batched in under 16.7 ms (median of 40 frames, after a warm-up that fills the text atlas)."""
    import time

    from zapada.app.viewers.percussion.percussion_viewer import PercussionHits
    from zapada.instruments.percussion_sounds import load_lanes

    generator = np.random.default_rng(7)
    starts = np.sort(generator.uniform(0.0, DURATION, 900))

    def dense(low: int, high: int) -> NoteIndex:
        return NoteIndex([{"start": float(start), "end": float(start) + 0.15,
                           "pitch": int(generator.integers(low, high)), "velocity": 80} for start in starts])

    clock = PlaybackClock(DURATION)
    widget = MultitrackView(clock)
    qtbot.addWidget(widget)
    widget.resize(1366, 768)
    lanes = [make_lane(track, "melodic") for track in ("guitar", "trumpet", "oboe", "bass")]
    for lane in lanes:
        lane.notes = dense(48, 76)
    group = make_lane("vocals", "group")
    group.notes, group.is_group, group.is_family = None, True, True
    group.layers = [(QColor(theme.ACCENT), dense(55, 70)), (QColor("#56b4e9"), dense(50, 62)),
                    (QColor("#fa9b1d"), dense(60, 72))]
    percussion = make_lane("drums", "percussion")
    percussion.notes = None
    percussion.percussion_hits = PercussionHits(
        starts=starts, velocities=generator.integers(30, 120, len(starts)).astype(np.int16),
        lanes=(np.arange(len(starts)) % 6).astype(np.int16), drums=np.zeros(len(starts), dtype=np.int8),
        is_hollow=np.zeros(len(starts), dtype=bool), lane_list=tuple(load_lanes()[:6]))
    kit = make_lane("kit", "drums")
    kit.drum_hits = DrumHits(starts=starts, velocities=np.full(len(starts), 90), lanes=np.arange(len(starts)) % 6)
    widget.set_lanes([group, percussion, kit, *lanes])
    widget.set_timeline(DURATION, np.arange(0.0, 60.0, 2.0), np.arange(1, 31))
    widget.show()
    QTest.qWaitForWindowExposed(widget)
    widget.canvas.time_view.start = 0.0
    for _ in range(3):
        paint(widget)
    durations = []
    for _ in range(40):
        began = time.perf_counter()
        widget.canvas.paint_scene(QuadBatch(), OffscreenImages())
        durations.append((time.perf_counter() - began) * 1000.0)
    assert float(np.median(durations)) < FRAME_BUDGET_MS
