"""The roll lane (VIS-28): pitch range, key columns, tones per line, the time of a point and the
batch it draws in Scroll and in Falling."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFontMetricsF
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.note_index import overlapping_positions
from zapada.app.viewers.piano.piano_roll import LABEL_FONT_SIZE, source_label
from zapada.app.viewers.roll_lane import (
    FALLING,
    MIN_PITCH_ROWS,
    SCROLL,
    RollLane,
    build_roll_lane_notes,
    key_columns,
    line_shades,
    pitch_range,
)
from zapada.app.viewers.viewer_engine import OffscreenImages
from zapada.instruments.keyboard_geometry import HIGHEST_PITCH, LOWEST_PITCH

RECT = QRectF(0, 0, 800, 300)


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def lane_with(mode: str, count: int = 20) -> RollLane:
    lane = RollLane("test")
    lane.set_mode(mode)
    starts = np.linspace(0.0, 4.0, count)
    lane.set_notes(build_roll_lane_notes(starts, starts + 0.3, np.full(count, 60) + np.arange(count) % 5,
                                         np.arange(count) % 2, (QColor("#ff0000"), QColor("#0000ff"))))
    return lane


def test_an_empty_range_has_a_default_value():
    assert pitch_range(np.zeros(0, dtype=np.int16)) == (55, 79)


def test_the_range_carries_a_margin_and_never_goes_below_the_minimum_rows():
    low, high = pitch_range(np.array([60, 62]))
    assert high - low + 1 >= MIN_PITCH_ROWS and low <= 58 and high >= 64
    low, high = pitch_range(np.array([30, 90]))
    assert (low, high) == (30 - 2, 90 + 2)


def test_the_range_stays_inside_the_88_keys():
    low, high = pitch_range(np.array([LOWEST_PITCH]))
    assert low == LOWEST_PITCH and high - low + 1 >= MIN_PITCH_ROWS
    low, high = pitch_range(np.array([HIGHEST_PITCH]))
    assert high == HIGHEST_PITCH and high - low + 1 >= MIN_PITCH_ROWS


def test_the_key_columns_fill_the_width():
    xs, widths = key_columns(60, 72, 600.0)
    assert xs[0] == pytest.approx(0.0) and (xs + widths).max() == pytest.approx(600.0)
    assert len(xs) == 13 and (widths > 0).all()


def test_the_notes_are_sorted_by_start_and_keep_their_line():
    notes = build_roll_lane_notes([2.0, 0.0, 1.0], [2.5, 0.5, 1.5], [62, 60, 61], [1, 0, 1],
                                  (QColor("#fff"), QColor("#000")))
    assert list(notes.starts) == [0.0, 1.0, 2.0]
    assert list(notes.pitches) == [60, 61, 62] and list(notes.lines) == [0, 1, 1]
    assert len(notes) == 3 and not len(build_roll_lane_notes([], [], [], [], ()))


def test_each_line_has_its_tone_and_the_first_is_the_lightest():
    color = QColor("#e8a33a")
    assert line_shades(color, 1) == (color,)
    shades = line_shades(color, 3)
    assert len(shades) == 3 and len({shade.name() for shade in shades}) == 3
    assert shades[0].valueF() >= shades[1].valueF() >= shades[2].valueF()


def test_in_scroll_time_comes_from_x_and_in_falling_from_y():
    scroll, falling = lane_with(SCROLL), lane_with(FALLING)
    left = scroll.plot_rect(RECT).left()
    assert scroll.time_at_point(left, 10, RECT, 5.0, 8.0) == pytest.approx(scroll.time_at_x(left, RECT, 5.0, 8.0))
    assert scroll.time_at_point(RECT.right(), 10, RECT, 5.0, 8.0) > scroll.time_at_point(left, 10, RECT, 5.0, 8.0)
    plot = falling.plot_rect(RECT)
    assert falling.time_at_point(0, plot.bottom(), RECT, 5.0, 8.0) == pytest.approx(5.0)
    assert falling.time_at_point(0, plot.top(), RECT, 5.0, 8.0) == pytest.approx(5.0 + falling.lookahead(8.0))


def test_the_notes_area_leaves_room_for_the_keyboard():
    scroll, falling = lane_with(SCROLL), lane_with(FALLING)
    assert scroll.plot_rect(RECT).left() > RECT.left() and scroll.plot_rect(RECT).height() == RECT.height()
    assert falling.plot_rect(RECT).bottom() < RECT.bottom() and falling.plot_rect(RECT).width() == RECT.width()


def test_the_transposition_moves_the_shown_range():
    lane = lane_with(SCROLL)
    before = lane._low
    lane.set_transpose(12)
    assert lane._low == before + 12


@pytest.mark.parametrize("mode", [SCROLL, FALLING])
def test_draws_notes_into_the_batch(mode):
    lane = lane_with(mode)
    batch = QuadBatch()
    lane.paint(batch, OffscreenImages(), RECT, 2.0, 6.0, 1.0)
    empty = RollLane("vacio")
    empty.set_mode(mode)
    empty_batch = QuadBatch()
    empty.paint(empty_batch, OffscreenImages(), RECT, 2.0, 6.0, 1.0)
    assert len(batch) > len(empty_batch) > 0


@pytest.mark.parametrize("name", ["Piano separado", "Separated piano"])
def test_a_source_name_fits_whole_in_the_keyboard_column(name):
    assert source_label(name, QFontMetricsF(theme.ui_font(LABEL_FONT_SIZE))) == name


def test_overlapping_positions_keeps_long_notes_and_the_border_rule():
    starts = np.array([0.0, 1.0, 2.0, 5.0])
    ends = np.array([10.0, 2.0, 3.0, 6.0])
    longest = float((ends - starts).max())
    assert overlapping_positions(starts, ends, longest, 4.0, 5.5).tolist() == [0, 3]
    assert overlapping_positions(starts, ends, longest, 2.0, 2.5).tolist() == [0, 2]
    assert overlapping_positions(starts, ends, longest, 2.0, 2.5, is_inclusive=True).tolist() == [0, 1, 2]
    assert overlapping_positions(starts[:0], ends[:0], 0.0, 0.0, 1.0).tolist() == []


def test_a_roll_lane_keeps_the_longest_note_of_its_part():
    notes = build_roll_lane_notes([0.0, 1.0], [0.5, 4.0], [60, 62], [0, 0], ())
    assert notes.longest == pytest.approx(3.0)
