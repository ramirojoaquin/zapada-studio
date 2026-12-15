"""The boundaries inside the canvas viewers (string fingerboard and lane, fingering panel and lane, drum kit): where
each one is, how a drag turns into the share the work remembers, the limits that keep each part readable and the
reset to the default proportion."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from zapada.app.viewers.drums.drum_viewer import DrumWidget
from zapada.app.viewers.part_split import FALLING_PART, KIT_WIDTH_PART, MAIN_PART, clamp_share
from zapada.app.viewers.roll_lane import FALLING, SCROLL
from zapada.app.viewers.strings.string_layout import GUITAR_KIND, LANE_CAPTION_HEIGHT, MIN_LANE_HEIGHT
from zapada.app.viewers.strings.string_viewer import StringScene, StringViewerWidget
from zapada.app.viewers.viewer_catalog import VALVES_VIEWER
from zapada.app.viewers.winds.fingering_viewers import FingeringCanvas
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.view_state import MAX_PART_SHARE, MIN_PART_SHARE


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def sized(widget, width: int = 900, height: int = 560):
    widget.resize(width, height)
    return widget


STANDARD_GUITAR_TUNING = (40, 45, 50, 55, 59, 64)


def test_the_string_lane_boundary_follows_the_dragged_share_and_resets():
    viewer = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND))
    viewer.set_string_scene(StringScene(tuning=STANDARD_GUITAR_TUNING))
    spot = viewer.part_spot()
    assert spot is not None and spot.key == MAIN_PART and spot.orientation == Qt.Orientation.Vertical
    default_top = viewer.lane_rect().top()
    share = viewer.move_part(spot, spot.position - 100)
    assert viewer.part_shares == {MAIN_PART: share}
    assert viewer.lane_rect().top() == pytest.approx(default_top - 100)
    assert viewer.part_spot().position == pytest.approx(spot.position - 100)
    viewer.reset_part(MAIN_PART)
    assert viewer.part_shares == {} and viewer.lane_rect().top() == pytest.approx(default_top)


def test_a_stored_share_gives_the_same_lane_when_the_viewer_is_restored():
    first = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND))
    spot = first.part_spot()
    first.move_part(spot, spot.position - 80)
    second = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND))
    second.set_part_shares(first.part_shares)
    assert second.lane_rect() == first.lane_rect()


def test_an_empty_string_viewer_starts_its_boundary_inside_its_limits():
    spot = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND)).part_spot()
    assert spot.minimum <= spot.position <= spot.maximum


def test_the_string_boundary_stops_where_each_part_stays_readable():
    viewer = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND))
    spot = viewer.part_spot()
    viewer.move_part(spot, -500)
    assert viewer.part_spot().position == pytest.approx(spot.minimum)
    viewer.move_part(spot, 5000)
    assert viewer.lane_rect().height() >= MIN_LANE_HEIGHT
    assert viewer.part_spot().position == pytest.approx(spot.maximum)
    assert viewer.height() - viewer.part_spot().position - LANE_CAPTION_HEIGHT >= MIN_LANE_HEIGHT - 0.5


def test_a_compact_string_viewer_has_no_boundary():
    viewer = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND), height=120)
    assert viewer.part_spot() is None


def test_the_falling_roll_of_the_strings_has_its_own_boundary_and_share():
    viewer = sized(StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND), height=640)
    viewer.set_notes_mode(FALLING)
    spot = viewer.part_spot()
    assert spot is not None and spot.key == FALLING_PART
    default_roll = viewer.roll_height()
    viewer.move_part(spot, default_roll + 60)
    assert viewer.roll_height() == pytest.approx(default_roll + 60)
    viewer.set_notes_mode(SCROLL)
    assert viewer.part_spot().key == MAIN_PART
    assert MAIN_PART not in viewer.part_shares


def test_the_fingering_lane_boundary_moves_and_resets():
    viewer = sized(FingeringCanvas(VALVES_VIEWER, PlaybackClock(10.0)), height=520)
    spot = viewer.part_spot()
    assert spot is not None and spot.key == MAIN_PART
    default_height = viewer.lane_height()
    viewer.move_part(spot, spot.position - 50)
    assert viewer.lane_height() == pytest.approx(default_height + 50)
    viewer.reset_part(MAIN_PART)
    assert viewer.lane_height() == pytest.approx(default_height)


def test_the_drum_kit_has_a_width_in_the_lanes_and_a_height_in_falling():
    viewer = sized(DrumWidget(PlaybackClock(10.0)), width=1000, height=500)
    spot = viewer.part_spot()
    assert spot is not None and spot.key == KIT_WIDTH_PART and spot.orientation == Qt.Orientation.Horizontal
    default_width = viewer.kit_width()
    viewer.move_part(spot, default_width + 80)
    assert viewer.kit_width() == pytest.approx(default_width + 80)
    viewer.set_notes_mode(FALLING)
    falling = viewer.part_spot()
    assert falling.key == FALLING_PART and falling.orientation == Qt.Orientation.Vertical
    default_height = viewer.falling_kit_height()
    viewer.move_part(falling, falling.position - 40)
    assert viewer.falling_kit_height() == pytest.approx(default_height + 40)


def test_a_drag_beyond_the_limits_stops_at_them():
    viewer = sized(DrumWidget(PlaybackClock(10.0)), width=1000, height=500)
    spot = viewer.part_spot()
    assert viewer.move_part(spot, 0) == pytest.approx(spot.minimum / 1000)
    assert viewer.move_part(spot, 100000) == pytest.approx(spot.maximum / 1000)
    assert viewer.kit_width() == pytest.approx(spot.maximum)


def test_a_share_is_kept_between_the_least_and_the_most_a_part_can_take():
    assert clamp_share(0.0) == MIN_PART_SHARE and clamp_share(2.0) == MAX_PART_SHARE
    assert clamp_share(0.4) == 0.4
