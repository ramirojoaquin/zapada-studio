"""Approach cues and the upcoming notes: the fade in, the shared state that hides the notes coming and the cues drawn
in each mode (unit level; the viewers are covered by their own tests)."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QPointF

from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.approach_cues import (
    FADE_MAX_OPACITY,
    RING_START_SCALE,
    UPCOMING,
    ApproachRings,
    CueMode,
    RingTargets,
    fade_opacity,
    with_rooms,
    without_upcoming,
)
from zapada.app.viewers.drums.drum_kit import KIT_HEIGHT, KIT_WIDTH, kit_shapes, piece_places


class RecordingSink:
    """Keeps the images the cues register, as the GPU renderer would."""

    def __init__(self) -> None:
        self.images: dict[str, object] = {}

    def set_image(self, key: str, image, version) -> None:
        self.images[key] = image

    def discard_image(self, key: str) -> None:
        self.images.pop(key, None)


def test_the_fade_rises_gently_from_nothing_to_its_top_at_the_attack():
    assert fade_opacity(2.0, lead=2.0) == pytest.approx(0.0)
    assert fade_opacity(1e-6, lead=2.0) == pytest.approx(FADE_MAX_OPACITY, abs=1e-5)
    assert fade_opacity(0.0, lead=2.0) == 0.0 and fade_opacity(2.1, lead=2.0) == 0.0
    values = [fade_opacity(seconds, lead=2.0) for seconds in (1.9, 1.5, 1.0, 0.5, 0.1)]
    assert values == sorted(values)
    # Eased: the first quarter of the lead rises less than a quarter of the way.
    assert fade_opacity(1.5, lead=2.0) < FADE_MAX_OPACITY / 4


def test_hiding_the_upcoming_notes_keeps_only_those_already_started_and_turns_the_cue_off():
    starts = np.array([0.0, 1.0, 2.0, 3.0])
    positions = np.arange(4)
    assert without_upcoming(starts, positions, 1.5).tolist() == [0, 1, 2, 3]
    UPCOMING.is_shown = False
    assert without_upcoming(starts, positions, 1.5).tolist() == [0, 1]
    assert UPCOMING.cue_mode() == CueMode.OFF
    UPCOMING.is_shown = True
    UPCOMING.cue = CueMode.FADE
    assert UPCOMING.cue_mode() == CueMode.FADE


@pytest.mark.parametrize("mode, expected", [(CueMode.OFF, 0), (CueMode.FADE, 1), (CueMode.RING, 1)])
def test_the_cues_cover_the_notes_inside_the_lead_in_each_mode(mode, expected):
    targets = RingTargets(np.array([0.5, 1.2, 1.8, 4.0]), (("a",), ("b",), ("c",), ("a",)), (0xFF336699,) * 4)
    places = {("a",): (QPointF(10, 10), 5.0, 10.0), ("b",): (QPointF(30, 10), 5.0, 10.0)}
    batch, sink = QuadBatch(), RecordingSink()
    # At 1.0 with a 2 second lead: b and c are coming (a already sounded, the second a is too far), c has no spot.
    count = ApproachRings("test").paint(batch, sink, targets, places, 1.0, mode=mode, lead=2.0)
    assert count == expected and len(batch) == count
    assert all(("fill" in key) == (mode == CueMode.FADE) for key in sink.images)


def test_the_ring_starts_larger_than_the_spot_and_the_fade_keeps_its_size():
    targets = RingTargets(np.array([2.0]), (("a",),), (0xFF336699,))
    places = {("a",): (QPointF(50, 50), 10.0, 30.0)}
    sizes = {}
    for mode in (CueMode.RING, CueMode.FADE):
        batch = QuadBatch()
        ApproachRings("test").paint(batch, RecordingSink(), targets, places, 1.0, mode=mode, lead=2.0)
        rows = batch.instances()
        sizes[mode] = float(rows[0, 2])
    assert sizes[CueMode.FADE] == pytest.approx(20.0)
    assert sizes[CueMode.RING] > sizes[CueMode.FADE]


def test_each_kit_piece_has_a_spot_inside_the_drawing():
    places = piece_places(400.0, 300.0, 3)
    assert set(places) == {shape.piece for shape in kit_shapes(3)}
    scale = min(400.0 / KIT_WIDTH, 300.0 / KIT_HEIGHT)
    left = (400.0 - KIT_WIDTH * scale) / 2
    for x, y, radius in places.values():
        assert left <= x <= 400.0 - left and 0 <= y <= 300.0 and radius > 0


def ring_rows(targets, places, now, lead=4.0):
    batch = QuadBatch()
    ApproachRings("test").paint(batch, RecordingSink(), targets, places, now, mode=CueMode.RING, lead=lead)
    return batch.instances()


def test_a_spot_gets_only_the_ring_of_its_nearest_coming_note():
    """Repeated notes on one string position (or one key) do not pile up concentric rings: only the next one rings,
    even when 2 places of the viewer land on the same spot (2 notes on the same fret)."""
    targets = RingTargets(np.array([1.5, 2.5, 3.0, 3.5]), (("a",), ("a",), ("same",), ("b",)), (0xFF336699,) * 4)
    places = {("a",): (QPointF(10, 10), 5.0, 8.0), ("same",): (QPointF(10, 10), 5.0, 8.0),
              ("b",): (QPointF(40, 10), 5.0, 8.0)}
    rows = ring_rows(targets, places, 1.0)
    centers = [(round(row[0] + row[2] / 2), round(row[1] + row[3] / 2)) for row in rows]
    assert sorted(centers) == [(10, 10), (40, 10)]
    nearest = next(row for row in rows if round(row[0] + row[2] / 2) == 10)
    # The ring of (10, 10) is that of the note at 1.5 s: 0.5 s before its attack, almost closed.
    assert float(nearest[2]) / 2 < 6.0


def test_the_ring_is_born_inside_its_room_and_closes_onto_the_dot():
    targets = RingTargets(np.array([4.0]), (("a",),), (0xFF336699,))
    places = {("a",): (QPointF(50, 50), 10.0, 14.0)}
    born = ring_rows(targets, places, 0.001)
    assert float(born[0, 2]) / 2 == pytest.approx(14.0, abs=0.05)
    closing = ring_rows(targets, places, 3.999)
    assert float(closing[0, 2]) / 2 == pytest.approx(10.0, abs=0.05)
    # Plenty of room: still no larger than RING_START_SCALE times the dot.
    roomy = ring_rows(targets, {("a",): (QPointF(50, 50), 10.0, 500.0)}, 0.001)
    assert float(roomy[0, 2]) / 2 == pytest.approx(10.0 * RING_START_SCALE, abs=0.1)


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
