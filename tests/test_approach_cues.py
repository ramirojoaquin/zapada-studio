"""Approach cues of the instrument drawings: the window, the next hit per spot, the outline shapes and the shared
state (unit level; the viewers are covered by their own tests)."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRectF

from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.approach_cues import (
    DEFAULT_CUE_SECONDS,
    FADE_MAX_OPACITY,
    MAX_CUE_SECONDS,
    MIN_CUE_SECONDS,
    RING_START_SCALE,
    UPCOMING,
    CueMode,
    KeySpot,
    RingTargets,
    clamp_cue_seconds,
    fade_opacity,
    paint_cues,
    ring_opacity,
    ring_scale,
    with_rooms,
)
from zapada.app.viewers.drums.drum_kit import KIT_HEIGHT, KIT_WIDTH, kit_shapes, piece_places


def test_the_window_defaults_to_half_a_second_and_is_kept_between_a_quarter_and_2_seconds():
    assert UPCOMING.seconds == DEFAULT_CUE_SECONDS == 0.5
    assert clamp_cue_seconds(0.1) == MIN_CUE_SECONDS == 0.25
    assert clamp_cue_seconds(9.0) == MAX_CUE_SECONDS == 2.0
    assert clamp_cue_seconds(1.0) == 1.0


def test_the_fade_rises_gently_from_nothing_to_its_top_at_the_attack():
    assert fade_opacity(2.0, lead=2.0) == pytest.approx(0.0)
    assert fade_opacity(1e-6, lead=2.0) == pytest.approx(FADE_MAX_OPACITY, abs=1e-5)
    assert fade_opacity(0.0, lead=2.0) == 0.0 and fade_opacity(2.1, lead=2.0) == 0.0
    values = [fade_opacity(seconds, lead=2.0) for seconds in (1.9, 1.5, 1.0, 0.5, 0.1)]
    assert values == sorted(values)
    assert fade_opacity(1.5, lead=2.0) < FADE_MAX_OPACITY / 4


def test_the_ring_is_translucent_slightly_larger_than_the_spot_and_closes_onto_it():
    assert ring_scale(DEFAULT_CUE_SECONDS) == pytest.approx(RING_START_SCALE) and RING_START_SCALE < 1.5
    assert ring_scale(1e-6) == pytest.approx(1.0, abs=1e-4)
    assert ring_scale(0.0) is None and ring_scale(DEFAULT_CUE_SECONDS + 0.01) is None
    assert ring_opacity(DEFAULT_CUE_SECONDS) < ring_opacity(0.1) < ring_opacity(0.0) < 1.0


def test_the_state_toggles_between_no_cue_and_the_last_style():
    UPCOMING.choose(CueMode.FADE)
    assert UPCOMING.is_shown and UPCOMING.toggled() == CueMode.OFF
    UPCOMING.choose(CueMode.OFF)
    assert not UPCOMING.is_shown and UPCOMING.cue_mode() == CueMode.OFF and UPCOMING.toggled() == CueMode.FADE


def rows_of(targets, places, now, mode=CueMode.RING, seconds=DEFAULT_CUE_SECONDS):
    batch = QuadBatch()
    paint_cues(batch, targets, places, now, mode=mode, seconds=seconds)
    return batch.instances()


@pytest.mark.parametrize("mode, expected", [(CueMode.OFF, 0), (CueMode.FADE, 1), (CueMode.RING, 1)])
def test_the_cues_cover_the_next_note_inside_the_window_in_each_mode(mode, expected):
    targets = RingTargets(np.array([0.5, 1.2, 1.8, 4.0]), (("a",), ("b",), ("c",), ("a",)))
    places = {("a",): (QPointF(10, 10), 5.0, 10.0), ("b",): (QPointF(30, 10), 5.0, 10.0)}
    # At 1.0 with a 2 second window: b and c are coming (a already sounded, the second a is too far), c has no spot.
    assert len(rows_of(targets, places, 1.0, mode, 2.0)) == expected


def test_a_cue_exists_only_inside_the_window_and_is_gone_at_the_hit():
    targets = RingTargets(np.array([2.0]), (("a",),))
    places = {("a",): (QPointF(50, 50), 10.0, 30.0)}
    assert len(rows_of(targets, places, 1.4)) == 0
    assert len(rows_of(targets, places, 1.6)) == 1
    assert len(rows_of(targets, places, 1.999)) == 1
    assert len(rows_of(targets, places, 2.0)) == 0 and len(rows_of(targets, places, 2.3)) == 0
    # A longer window, set by the person, brings it in earlier.
    assert len(rows_of(targets, places, 1.0, seconds=1.5)) == 1 and len(rows_of(targets, places, 1.0)) == 0


def test_the_window_comes_from_the_shared_state_unless_given():
    targets = RingTargets(np.array([2.0]), (("a",),))
    places = {("a",): (QPointF(50, 50), 10.0, 30.0)}
    batch = QuadBatch()
    UPCOMING.seconds = 1.0
    assert paint_cues(batch, targets, places, 0.5) == 0 and paint_cues(batch, targets, places, 1.2) == 1
    UPCOMING.seconds = 2.0
    assert paint_cues(batch, targets, places, 0.5) == 1


def test_the_ring_starts_a_little_larger_than_the_spot_and_the_fade_keeps_its_size():
    targets = RingTargets(np.array([2.0]), (("a",),))
    places = {("a",): (QPointF(50, 50), 10.0, 30.0)}
    ring = rows_of(targets, places, 1.5 + 1e-3)
    fade = rows_of(targets, places, 1.5 + 1e-3, CueMode.FADE)
    assert float(fade[0, 2]) == pytest.approx(20.0)
    assert 20.0 < float(ring[0, 2]) <= 20.0 * RING_START_SCALE + 0.1


def test_a_key_gets_a_rounded_rectangle_that_closes_onto_it():
    key = QRectF(100, 60, 20, 50)
    targets = RingTargets(np.array([1.0]), ((60,),))
    places = {(60,): KeySpot(key)}
    born = rows_of(targets, places, 0.5 + 1e-3)
    assert float(born[0, 2]) > key.width() and float(born[0, 3]) > key.height()
    closed = rows_of(targets, places, 1.0 - 1e-3)
    assert float(closed[0, 2]) == pytest.approx(key.width(), abs=0.1) and float(closed[0, 3]) == pytest.approx(
        key.height(), abs=0.1)
    # A rectangle, not a circle: its sides differ.
    assert float(closed[0, 2]) != float(closed[0, 3])
    assert len(rows_of(targets, places, 1.0)) == 0


def test_each_kit_piece_has_a_spot_inside_the_drawing():
    places = piece_places(400.0, 300.0, 3)
    assert set(places) == {shape.piece for shape in kit_shapes(3)}
    scale = min(400.0 / KIT_WIDTH, 300.0 / KIT_HEIGHT)
    left = (400.0 - KIT_WIDTH * scale) / 2
    for x, y, radius in places.values():
        assert left <= x <= 400.0 - left and 0 <= y <= 300.0 and radius > 0


def ring_rows(targets, places, now, lead=4.0):
    return rows_of(targets, places, now, seconds=lead)


def test_the_room_of_a_spot_is_half_the_way_to_its_nearest_neighbor():
    rooms = with_rooms({"a": (QPointF(0, 0), 5.0), "b": (QPointF(30, 0), 5.0), "c": (QPointF(30, 8), 6.0)})
    assert rooms["a"][2] == pytest.approx(15.0)
    # b and c are 8 apart: half is 4, less than their dots, so their rings start at the dots' own size.
    assert rooms["b"][2] == pytest.approx(5.0) and rooms["c"][2] == pytest.approx(6.0)


def test_the_neck_gives_each_ring_half_the_string_spacing():
    from zapada.app.viewers.strings.string_layout import Board

    board = Board(left=0.0, top=0.0, right=600.0, bottom=200.0, nut=40.0, first_fret=0, count=12,
                  string_ys=(20.0, 52.0, 84.0, 116.0, 148.0, 180.0))
    assert board.string_spacing() == pytest.approx(32.0)
    single = Board(left=0.0, top=10.0, right=600.0, bottom=50.0, nut=40.0, first_fret=0, count=12, string_ys=(30.0,))
    assert single.string_spacing() == pytest.approx(40.0)
