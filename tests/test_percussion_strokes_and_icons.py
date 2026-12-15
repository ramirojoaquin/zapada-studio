"""The percussion viewer by strokes (a row per distinct stroke of an instrument), the light of the drawing of each
instrument of a set, and the viewer a part of the track tree decides with."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from zapada.app.viewers.node_notes import derive_index, join_indexes
from zapada.app.viewers.note_index import HandNoteIndex, NoteArrays
from zapada.app.viewers.percussion.percussion_icons import (
    ICON_PAINTERS,
    lane_levels,
    light_step,
    paint_icon,
    set_layout,
)
from zapada.app.viewers.percussion.percussion_viewer import LANES_MODE, STROKES_MODE, build_percussion_hits
from zapada.app.viewers.viewer_catalog import NOTES_INSTRUMENT, opens_in_own_viewer, viewer_instrument
from zapada.audio.track_tree import GroupKind, TrackNode
from zapada.instruments.percussion_sounds import stroke_of_note
from zapada.works.parts import REASON_DERIVED, REASON_GROUP, Part


def part_of(node: TrackNode | None, reason: str = "", instrument: str | None = None, notes_source: str = "") -> Part:
    return Part(track="x", suggested_instrument=instrument, instrument=instrument, notes_source=notes_source,
                has_notes=False, reason=reason, stage="", node=node)


def test_a_conga_has_a_row_per_stroke_in_a_fixed_order():
    starts = np.array([0.0, 0.5, 1.0])
    hits = build_percussion_hits(starts, np.array([63, 62, 63]), np.array([100, 80, 90]), STROKES_MODE)
    assert hits.mode == STROKES_MODE
    assert sorted(hits.lane_ids) == ["conga-muted", "conga-open"]
    assert len(hits) == 3
    assert hits.lane_ids[int(hits.lanes[0])] == hits.lane_ids[int(hits.lanes[2])]


def test_the_same_notes_by_lane_group_the_strokes_of_an_instrument_in_one_row():
    notes = (np.array([0.0, 0.5]), np.array([63, 62]), np.array([100, 80]))
    by_lane = build_percussion_hits(*notes, LANES_MODE)
    by_stroke = build_percussion_hits(*notes, STROKES_MODE)
    assert len(by_lane.lane_ids) < len(by_stroke.lane_ids)


def test_a_stroke_is_its_sound_class_or_the_lane_when_the_note_is_a_family_one():
    assert stroke_of_note(63).id != stroke_of_note(62).id
    assert stroke_of_note(63).lane_id == stroke_of_note(62).lane_id


def test_a_lane_lights_with_the_velocity_of_its_hit_and_fades():
    starts, lanes = np.array([1.0, 1.0]), np.array([0, 1])
    velocities = np.array([120, 30])
    levels = lane_levels(starts, velocities, lanes, ("congas", "cowbell"), 1.0)
    assert levels["congas"] > levels["cowbell"] > 0.0
    later = lane_levels(starts, velocities, lanes, ("congas", "cowbell"), 1.2)
    assert 0.0 < later["congas"] < levels["congas"]
    assert lane_levels(starts, velocities, lanes, ("congas", "cowbell"), 0.9) == {}
    assert lane_levels(starts, velocities, lanes, ("congas", "cowbell"), 3.0) == {}
    assert light_step(0.0) == 0 and light_step(1.0) > light_step(0.4) > 0


def test_every_drawing_paints_something_and_the_lit_one_differs_from_the_off_one():
    for lane in (*ICON_PAINTERS, "unknown-lane"):
        images = []
        for level in (0.0, 1.0):
            image = QImage(48, 48, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            paint_icon(painter, 48.0, 48.0, lane, level, QColor("#fa9b1d"))
            painter.end()
            images.append(image)
        assert any(images[0].pixelColor(x, y).alpha() for x in range(48) for y in range(48)), lane
        assert images[0] != images[1], lane


def test_the_viewer_decides_with_what_the_group_kind_stands_for():
    voices = TrackNode("vocals", False, group_kind=GroupKind.VOICES, children=())
    assert viewer_instrument(part_of(voices, REASON_GROUP)) == "choir"
    kit = TrackNode("drums", False, group_kind=GroupKind.DRUM_KIT, children=())
    assert viewer_instrument(part_of(kit, REASON_GROUP)) == "drum-kit"
    # A drums track the work transcribed itself keeps the instrument it was given.
    assert viewer_instrument(part_of(kit, "", "percussion", "track-drums")) == "percussion"
    assert viewer_instrument(part_of(None, REASON_DERIVED, "drum-kit")) == "percussion"
    assert viewer_instrument(part_of(None)) == NOTES_INSTRUMENT


def test_groups_derived_leaves_and_unknown_tracks_open_in_their_own_viewer():
    family = TrackNode("other/woodwind", False, group_kind=GroupKind.FAMILY, children=())
    assert opens_in_own_viewer(part_of(family, REASON_GROUP))
    assert opens_in_own_viewer(part_of(None, REASON_DERIVED, "percussion"))
    assert opens_in_own_viewer(part_of(None))
    assert not opens_in_own_viewer(part_of(None, "", "guitar"))


def index_of(starts: list[float], pitches: list[int]) -> HandNoteIndex:
    count = len(starts)
    return HandNoteIndex.from_arrays(NoteArrays(
        np.array(starts), np.array(starts) + 0.1, np.array(pitches, dtype=np.int32), np.full(count, 90, dtype=np.int32),
        np.zeros(count, dtype=np.int8)))


def test_joined_indexes_keep_every_note_sorted_by_start_and_none_is_empty():
    joined = join_indexes([index_of([2.0, 0.5], [60, 62]), index_of([1.0], [55])])
    assert joined.starts.tolist() == [0.5, 1.0, 2.0] and joined.pitches.tolist() == [62, 55, 60]
    assert join_indexes([]) is None


def test_a_piece_of_the_kit_keeps_only_its_notes_among_the_drums():
    drums = index_of([0.0, 0.5, 1.0], [36, 38, 36])
    kick = derive_index(drums, "kick", False)
    assert kick.pitches.tolist() == [36, 36] and kick.starts.tolist() == [0.0, 1.0]


@pytest.mark.parametrize("count", range(1, 9))
def test_the_set_layout_fits_every_instrument_inside_its_area_without_overlap(count):
    area = QRectF(10, 10, 300, 400)
    rects = set_layout(count, area)
    assert len(rects) == count
    assert all(area.adjusted(-0.01, -0.01, 0.01, 0.01).contains(rect) for rect in rects)
    assert not any(first.intersected(second).width() > 0.01 and first.intersected(second).height() > 0.01
                   for index, first in enumerate(rects) for second in rects[index + 1:])


def test_the_set_layout_puts_up_to_3_in_a_row_and_more_in_2_rows():
    area = QRectF(0, 0, 300, 300)
    assert len({rect.top() for rect in set_layout(3, area)}) == 1
    assert len({rect.top() for rect in set_layout(6, area)}) == 2
    assert set_layout(0, area) == []
