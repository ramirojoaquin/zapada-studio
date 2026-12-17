"""Glides in the viewers: the piano roll, the falling roll and the roll lane draw the real curve joining the 2 notes,
and the strings viewer slides the finger along the string while the glide lasts."""
from __future__ import annotations

import numpy as np
import pytest
from gpu_raster import rasterize, render_scene
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.glide_lines import densify, segment_rects
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.piano_roll import PianoRollWidget, RollLayer
from zapada.app.viewers.roll_lane import (
    FALLING,
    SCROLL,
    RollLane,
    build_roll_lane_notes,
    key_columns,
    pitch_top,
    time_x,
)
from zapada.app.viewers.strings.string_layout import BOWED_KIND
from zapada.app.viewers.strings.string_viewer import OffscreenStringViewer, StringScene
from zapada.app.viewers.time_window import window_bounds
from zapada.app.viewers.viewer_catalog import WOODWIND_VIEWER
from zapada.app.viewers.viewer_engine import OffscreenImages, QuadFrame, render_frame
from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering, build_fingering
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.catalog import load_catalog
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, KEY_COUNT
from zapada.instruments.string_notes import build_bowed_notes

# B4 glides up a fourth (to E5) from 0.8 to 1.12 s; halfway, at 0.96 s, it is at 73.5.
CENTS = [round(500 * (1 - np.cos(np.pi * index / 20)) / 2) for index in range(21)]
GLIDE = {"start": 0.8, "end": 1.12, "from": 71, "to": 76, "step": 0.016, "cents": CENTS}
NOTES = [{"pitch": 71, "start": 0.5, "end": 1.0, "velocity": 100, "glide": GLIDE},
         {"pitch": 76, "start": 1.0, "end": 1.8, "velocity": 100}]
PLAIN = [{key: value for key, value in note.items() if key != "glide"} for note in NOTES]
HALFWAY, HALFWAY_PITCH = 0.96, 73.5
RECT = QRectF(0.0, 0.0, 900.0, 400.0)


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def is_curve_ink(color: QColor) -> bool:
    return min(color.red(), color.green(), color.blue()) > 150 and color.saturation() < 60


def has_line_near(image: QImage, x: float, y: float, reach: int = 2) -> bool:
    return any(is_curve_ink(image.pixelColor(round(x) + dx, round(y) + dy))
               for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1))


def test_the_spans_of_a_curve_go_along_time_in_scroll_and_across_it_in_falling():
    xs, ys = np.array([0.0, 10.0, 20.0]), np.array([50.0, 40.0, 40.0])
    assert segment_rects(xs, ys, 2.0).tolist() == [[0.0, 39.0, 10.0, 12.0], [10.0, 39.0, 10.0, 2.0]]
    assert segment_rects(ys, xs, 2.0, is_vertical=True).tolist() == [[39.0, 0.0, 12.0, 10.0], [39.0, 10.0, 2.0, 10.0]]


def test_a_steep_curve_gets_points_a_pixel_apart_so_it_reads_as_a_line():
    xs, ys = densify(np.array([0.0, 2.0, 4.0]), np.array([0.0, 10.0, 10.0]))
    assert len(xs) == 13 and xs[0] == 0.0 and xs[-1] == 4.0 and ys[-1] == 10.0
    assert np.abs(np.diff(ys)).max() <= 1.0 and np.abs(np.diff(xs)).max() <= 1.0


def make_piano_roll(notes) -> PianoRollWidget:
    clock = PlaybackClock()
    clock.duration = 10.0
    roll = PianoRollWidget(clock)
    roll.resize(900, 500)
    roll.set_layers([RollLayer("audio", HandNoteIndex(notes), QColor(240, 80, 80))])
    clock.jump(1.0)
    return roll


def test_the_piano_roll_draws_the_glide_between_its_2_notes():
    roll = make_piano_roll(NOTES)
    plot = roll.plot_rect()
    start, end = window_bounds(1.0, roll.window_seconds)
    row_height = plot.height() / KEY_COUNT
    x = plot.left() + (HALFWAY - start) * plot.width() / (end - start)
    y = plot.top() + (HIGHEST_PITCH - HALFWAY_PITCH) * row_height + row_height / 2
    assert has_line_near(render_scene(roll), x, y)
    assert not has_line_near(render_scene(make_piano_roll(PLAIN)), x, y)


def make_falling_roll(notes) -> FallingRollWidget:
    roll = FallingRollWidget()
    roll.resize(1040, 400)
    roll.set_geometry_mode("full")
    roll.set_notes(HandNoteIndex(notes))
    roll.set_lookahead(4)
    roll.set_time(0.5)
    return roll


def test_the_falling_roll_draws_the_glide_across_the_key_columns():
    roll = make_falling_roll(NOTES)
    geometry = roll.key_geometry()
    low, high = geometry.key(73), geometry.key(74)
    x = (low.center + high.center) / 2
    y = roll.time_to_y(HALFWAY, 0.5)
    assert has_line_near(render_scene(roll), x, y)
    assert not has_line_near(render_scene(make_falling_roll(PLAIN)), x, y)


def paint_lane(mode: str, notes, now: float) -> tuple[RollLane, QImage]:
    lane = RollLane("glides")
    lane.set_mode(mode)
    index = HandNoteIndex(notes)
    lane.set_notes(build_roll_lane_notes(index.starts, index.ends, index.pitches, np.zeros(len(index), dtype=np.int32),
                                         (QColor(240, 80, 80),), index.velocities, glides=index.glides))
    batch, images = QuadBatch(), OffscreenImages()
    lane.paint(batch, images, RECT, now, 4.0, 1.0)
    return lane, rasterize(batch, images.images, RECT.width(), RECT.height(), 1.0)


def test_the_roll_lane_draws_the_glide_in_scroll():
    lane, image = paint_lane(SCROLL, NOTES, 1.0)
    plot = lane.plot_rect(RECT)
    start, end = window_bounds(1.0, 4.0)
    row_height = plot.height() / lane.row_count
    x = float(time_x(HALFWAY, start, plot.left(), plot.width() / (end - start)))
    y = float(pitch_top(HALFWAY_PITCH, lane._high, plot.top(), row_height)) + row_height / 2
    assert has_line_near(image, x, y)
    assert not has_line_near(paint_lane(SCROLL, PLAIN, 1.0)[1], x, y)


def test_the_roll_lane_draws_the_glide_in_falling():
    lane, image = paint_lane(FALLING, NOTES, 0.5)
    plot = lane.plot_rect(RECT)
    xs, widths = key_columns(lane._low, lane._high, plot.width())
    centers = plot.left() + xs + widths / 2
    x = float(np.interp(HALFWAY_PITCH - lane._low, np.arange(len(centers)), centers))
    y = plot.bottom() - (HALFWAY - 0.5) * plot.height() / lane.lookahead(4.0)
    assert has_line_near(image, x, y)
    assert not has_line_near(paint_lane(FALLING, PLAIN, 0.5)[1], x, y)


def test_the_glides_follow_the_transposition_of_the_roll_lane():
    lane = RollLane("glides")
    index = HandNoteIndex(NOTES)
    lane.set_notes(build_roll_lane_notes(index.starts, index.ends, index.pitches, np.zeros(2, dtype=np.int32),
                                         (QColor(240, 80, 80),), glides=index.glides.shifted(-2)))
    assert lane.notes.glides.sources.tolist() == [69] and lane.notes.glides.targets.tolist() == [74]
    assert lane.notes.glides.pitches[-1] == pytest.approx(74.0)


def violin_viewer(notes) -> OffscreenStringViewer:
    violin = load_catalog().get("violin")
    index = HandNoteIndex(notes)
    string_notes = build_bowed_notes(index.starts, index.ends, index.pitches, violin, 0)
    viewer = OffscreenStringViewer(BOWED_KIND)
    viewer.set_string_scene(StringScene(string_notes, violin.strings, 0, 0, True, glides=index.glides))
    return viewer


def is_note_color(color: QColor) -> bool:
    return abs(color.hue() - theme.ACCENT.hue()) < 12 and color.saturation() > 120 and color.value() > 150


def test_the_violin_finger_slides_along_the_string_during_the_glide():
    viewer = violin_viewer(NOTES)
    notes = viewer.scene.notes
    leaving = int(np.flatnonzero(notes.pitches == 71)[0])
    string, fret = int(notes.strings[leaving]), int(notes.frets[leaving])
    assert viewer.glide_bend(leaving, 0.7) == 0.0
    assert viewer.glide_bend(leaving, HALFWAY) == pytest.approx(2.5, abs=0.01)
    image = render_frame(QuadFrame(viewer), 1440, 560, HALFWAY, 1.0)
    board = viewer.board(0)
    y = round(board.string_ys[string])
    slid = board.fret_line_x(fret + 2.5)
    assert viewer.vibration_start(board, leaving, 2.5) == pytest.approx(slid)
    # The finger is where the glide is, past the place of the note it left, and the string sounds from there.
    assert is_note_color(image.pixelColor(round(slid) - 10, y))
    assert not is_note_color(image.pixelColor(round(board.fret_line_x(fret)) - 10, y))
    plain = render_frame(QuadFrame(violin_viewer(PLAIN)), 1440, 560, HALFWAY, 1.0)
    assert is_note_color(plain.pixelColor(round(board.fret_line_x(fret)) - 10, y))


def test_the_glides_follow_the_octave_a_viewer_moved_their_note_to():
    glides = HandNoteIndex(NOTES).glides
    moved = glides.follow_notes(np.array([0.5, 1.0]), np.array([1.0, 1.8]), np.array([83, 88]))
    assert moved.sources.tolist() == [83] and moved.targets.tolist() == [88]
    assert moved.pitches[-1] == pytest.approx(88.0)
    written = glides.follow_notes(np.array([0.5]), np.array([1.0]), np.array([73]))
    assert written.sources.tolist() == [73] and written.targets.tolist() == [78]
    kept = glides.follow_notes(np.array([2.0]), np.array([3.0]), np.array([72]))
    assert kept.sources.tolist() == [71]


def clarinet_roll(notes) -> OffscreenFingering:
    built = build_fingering(WOODWIND_VIEWER, HandNoteIndex(notes), "clarinet-bb", {}, 0, theme.ACCENT)
    scene = OffscreenFingering(WOODWIND_VIEWER)
    scene.set_line(built.line, built.context)
    scene.set_notes_mode(SCROLL)
    scene.set_window_seconds(4.0)
    return scene


def test_the_wind_roll_draws_the_glide_at_the_written_pitch_of_a_transposing_instrument():
    scene = clarinet_roll(NOTES)
    glides = scene.roll_lane.notes.glides
    # A clarinet in B flat is written a tone above what sounds, the same as its notes in the roll.
    assert glides.sources.tolist() == [73] and glides.targets.tolist() == [78]
    assert scene.roll_lane.notes.pitches.tolist() == [73, 78]
    width, height = 1100, 520
    image = render_frame(QuadFrame(scene), width, height, 1.0, 1.0)
    lane = scene.roll_lane
    rect = scene.roll_rect()
    plot = lane.plot_rect(rect)
    start, end = window_bounds(1.0, 4.0)
    row_height = plot.height() / lane.row_count
    x = float(time_x(HALFWAY, start, plot.left(), plot.width() / (end - start)))
    y = float(pitch_top(HALFWAY_PITCH + 2, lane._high, plot.top(), row_height)) + row_height / 2
    assert has_line_near(image, x, y)
    assert not has_line_near(render_frame(QuadFrame(clarinet_roll(PLAIN)), width, height, 1.0, 1.0), x, y)
