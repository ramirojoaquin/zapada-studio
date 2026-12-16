"""Button accordion and button tablature: the button choice of the C and B systems, the
tablature numbering, the ring size by time, the time lane, the piano accordion (treble keys and Stradella bass) and
the off-screen frames of the bandoneon and the accordions (no window: QT_QPA_PLATFORM=offscreen)."""
import itertools
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.approach_cues import (
    CUE_MODES,
    RING_LEAD_SECONDS,
    RING_START_SCALE,
    UPCOMING,
    CueMode,
    RingTargets,
    ring_opacity,
    ring_scale,
    upcoming_rings,
)
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.viewers.time_lane import GUTTER_WIDTH, LaneNotes, LaneRow, TimeLane, bar_rect
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.app.viewers.winds.button_tablature import bandoneon_row, build_lane_notes, build_ring_targets
from zapada.app.viewers.winds.fingering_diagrams import (
    PanelContext,
    accordion_geometry,
    button_places,
    panel_rects,
    stradella_button_text,
    stradella_label,
)
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    OPTION_ROWS,
    OPTION_SYSTEM,
    PIANO_ACCORDION_VIEWER,
    build_bandoneon_line,
    build_button_accordion_line,
    build_piano_accordion_line,
    left_hand_mask,
)
from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering, build_fingering
from zapada.instruments import button_accordion, stradella
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note

CATALOG = load_catalog()
WIDTH, HEIGHT = 1280, 420


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def melody(*names: str, first: float = 1.0, step: float = 0.5):
    starts = first + np.arange(len(names)) * step
    return starts, starts + step * 0.9, np.array([parse_note(name) for name in names], dtype=np.int32)


@pytest.mark.parametrize("system", button_accordion.SYSTEMS)
def test_with_3_rows_each_note_has_one_button_and_with_5_some_have_two(system):
    three = button_accordion.load_buttons(system, 3)
    five = button_accordion.load_buttons(system, 5)
    assert len({button.midi for button in three}) == len(three)
    assert {button.midi for button in three} == set(range(button_accordion.LOWEST_MIDI,
                                                          button_accordion.HIGHEST_MIDI + 1))
    assert len(five) > len(three) and len({button.midi for button in five}) == len(three)


def test_the_rows_of_the_c_and_b_systems_place_each_note_where_their_layout_says():
    """C4 (60) on row 2 of both systems; C#4 goes up to row 3 on the C and down to row 1 on the B (the order of the
    rows is the inverse)."""
    rows = {system: {midi: {button.row for button in button_accordion.buttons_for(system, 3, midi)}
                     for midi in (60, 61, 62)} for system in ("C", "B")}
    assert rows["C"] == {60: {2}, 61: {3}, 62: {1}}
    assert rows["B"] == {60: {2}, 61: {1}, 62: {3}}
    assert len(button_accordion.buttons_for("C", 5, 60)) == 2


def test_the_numbering_starts_at_1_on_the_lowest_button_of_each_row():
    for system in button_accordion.SYSTEMS:
        for row in range(1, 6):
            buttons = [button for button in button_accordion.load_buttons(system, 5) if button.row == row]
            assert [button.number for button in buttons] == list(range(1, len(buttons) + 1))
            assert [button.midi for button in buttons] == sorted(button.midi for button in buttons)


def test_the_shortest_path_chooses_neighbor_buttons_in_a_scale():
    scale = [60, 62, 64, 65, 67, 69, 71, 72]
    for system in button_accordion.SYSTEMS:
        path = button_accordion.assign_buttons(scale, system, 5)
        assert [chosen.midi for chosen, _ in path] == scale
        steps = [button_accordion.hand_distance(first[0], second[0]) for first, second in itertools.pairwise(path)]
        assert max(steps) < 3.0
        assert all(chosen.midi == other.midi for chosen, others in path for other in others)
        assert any(others for _, others in path)
    assert tuple(button_accordion.assign_buttons([], "C", 5)) == ()


def test_the_5_row_path_moves_no_farther_than_the_3_row_one():
    pitches = [60, 72, 61, 73, 60, 72]

    def total(row_count):
        path = button_accordion.assign_buttons(pitches, "C", row_count)
        return sum(button_accordion.hand_distance(first[0], second[0]) for first, second in itertools.pairwise(path))

    assert total(5) <= total(3)


def test_a_note_outside_the_accordion_range_raises_an_error():
    with pytest.raises(ValueError):
        button_accordion.assign_buttons([20], "C", 5)


def test_the_ring_matches_the_button_at_the_attack_and_grows_with_the_time_left():
    assert ring_scale(RING_LEAD_SECONDS) == pytest.approx(RING_START_SCALE)
    assert ring_scale(RING_LEAD_SECONDS / 2) == pytest.approx(1.0 + (RING_START_SCALE - 1.0) / 2)
    assert ring_scale(1e-6) == pytest.approx(1.0, abs=1e-5)
    assert ring_scale(0.0) is None and ring_scale(-0.2) is None and ring_scale(RING_LEAD_SECONDS + 0.01) is None
    sizes = [ring_scale(seconds) for seconds in (1.4, 1.0, 0.5, 0.1)]
    assert sizes == sorted(sizes, reverse=True)
    assert ring_opacity(RING_LEAD_SECONDS) < ring_opacity(0.5) < ring_opacity(0.0) == 1.0


def test_the_rings_belong_to_notes_attacking_within_the_lead_and_a_chord_brings_several():
    targets = RingTargets(np.array([1.0, 2.0, 2.0, 2.0, 5.0]), (("a", 1), ("a", 2), ("b", 3), ("b", 4), ("a", 5)),
                          (1, 2, 3, 4, 5))
    assert [ring[0] for ring in upcoming_rings(targets, 0.4)] == [("a", 1)]
    assert [ring[0] for ring in upcoming_rings(targets, 1.0)] == [("a", 2), ("b", 3), ("b", 4)]
    assert upcoming_rings(targets, 2.0) == []
    assert upcoming_rings(RingTargets(), 1.0) == []
    assert upcoming_rings(targets, 0.4)[0][2] == pytest.approx(0.6)


def test_the_bandoneon_tablature_puts_the_right_hand_on_top_and_the_bellows_in_the_row():
    line = build_bandoneon_line(*melody("C4", "D4", "E4", "C3"), CATALOG.get("bandoneon"))
    context = PanelContext(BANDONEON_VIEWER, CATALOG.get("bandoneon"), "written", "C", theme.ACCENT.rgba())
    lane = build_lane_notes(BANDONEON_VIEWER, line, context)
    assert len(lane.rows) == 4 and [row.group for row in lane.rows] == [0, 0, 1, 1]
    notes = [note for step in line.steps for note in step.notes]
    assert len(lane.labels) == len(notes) == len(lane.row_indexes)
    for note, label, row in zip(notes, lane.labels, lane.row_indexes, strict=True):
        chosen = note.choice.chosen
        assert label == str(chosen.number) and row == bandoneon_row(note)
        assert (row < 2) == (chosen.hand == "right")
    assert lane.starts.tolist() == line.note_starts.tolist()


def test_the_accordion_tablature_has_one_row_per_button_row_and_the_button_number():
    instrument = CATALOG.get("button-accordion")
    line = build_button_accordion_line(*melody("C4", "C#4", "D4"), instrument, "C", 3)
    context = PanelContext(BUTTON_ACCORDION_VIEWER, instrument, "written", "C", theme.ACCENT.rgba(), "C", 3)
    lane = build_lane_notes(BUTTON_ACCORDION_VIEWER, line, context)
    assert len(lane.rows) == 3 and lane.row_indexes.tolist() == [step.notes[0].button.row - 1 for step in line.steps]
    assert list(lane.labels) == [str(step.notes[0].button.number) for step in line.steps]
    targets = build_ring_targets(BUTTON_ACCORDION_VIEWER, line, context)
    assert targets.places == tuple((step.notes[0].button.row, step.notes[0].button.number) for step in line.steps)
    with pytest.raises(ValueError):
        build_lane_notes("woodwind", line, context)


def test_the_lane_turns_x_into_time_and_a_bar_is_never_narrower_than_its_label():
    lane = TimeLane("test")
    rect = QRectF(0, 100, 800, 90)
    now, window = 10.0, 6.0
    left = rect.left() + GUTTER_WIDTH
    assert lane.time_at_x(left, rect, now, window) < now < lane.time_at_x(rect.right(), rect, now, window)
    assert lane.time_at_x(rect.right(), rect, now, window) - lane.time_at_x(left, rect, now, window) == \
        pytest.approx(window)
    _, _, width, _ = bar_rect(0, 20, 10, 12, 18)
    assert width >= 18
    lane.set_notes(LaneNotes((LaneRow("a"), LaneRow("b"))))
    assert lane.preferred_height(400) == pytest.approx(2 * 20 + 8)


def test_the_options_set_the_system_and_the_rows():
    starts, ends, pitches = melody("C4", "E4")
    index = SimpleNamespace(starts=starts, ends=ends, pitches=pitches)
    options = {OPTION_SYSTEM: "B", OPTION_ROWS: "3"}
    built = build_fingering(BUTTON_ACCORDION_VIEWER, index, "piano", options, 0, theme.ACCENT)
    assert (built.context.system, built.context.row_count) == ("B", 3)
    default = build_fingering(BUTTON_ACCORDION_VIEWER, index, "piano", {}, 0, theme.ACCENT)
    assert (default.context.system, default.context.row_count) == ("C", 5)


def scene(viewer: str, instrument_id: str, system: str = "C", rows: int = 5) -> OffscreenFingering:
    instrument = CATALOG.get(instrument_id)
    names = ("C4", "E4", "G4", "A4", "C5", "G4")
    if viewer == BANDONEON_VIEWER:
        line = build_bandoneon_line(*melody(*names), instrument)
        context = PanelContext(viewer, instrument, "written", "C", theme.ACCENT.rgba())
    else:
        line = build_button_accordion_line(*melody(*names), instrument, system, rows)
        context = PanelContext(viewer, instrument, "written", "C", theme.ACCENT.rgba(), system, rows)
    result = OffscreenFingering(viewer)
    result.set_line(line, context)
    return result


@pytest.mark.parametrize("viewer, instrument_id", [(BANDONEON_VIEWER, "bandoneon"),
                                                   (BUTTON_ACCORDION_VIEWER, "button-accordion")])
def test_each_anticipation_mode_changes_the_frame_and_the_lane_draws(viewer, instrument_id):
    frames = {}
    for mode in CUE_MODES:
        UPCOMING.cue = mode
        frames[mode] = render_frame(QuadFrame(scene(viewer, instrument_id)), WIDTH, HEIGHT, 1.6)
    UPCOMING.cue = CueMode.RING
    images = list(frames.values())
    assert all(first != second for position, first in enumerate(images) for second in images[position + 1:])
    assert render_frame(QuadFrame(scene(viewer, instrument_id)), WIDTH, HEIGHT, 1.6) == frames[CueMode.RING]
    # Upcoming notes hidden: no cue, whatever the mode.
    UPCOMING.is_shown = False
    try:
        assert render_frame(QuadFrame(scene(viewer, instrument_id)), WIDTH, HEIGHT, 1.6) == frames[CueMode.OFF]
    finally:
        UPCOMING.is_shown = True
    assert render_frame(QuadFrame(scene(viewer, instrument_id)), WIDTH, HEIGHT, 0.2) != frames[CueMode.RING]


def test_the_button_accordion_drawing_changes_with_the_system_and_the_rows():
    frames = {(system, rows): render_frame(QuadFrame(scene(BUTTON_ACCORDION_VIEWER, "button-accordion",
                                                           system, rows)), WIDTH, HEIGHT, 1.6)
              for system in ("C", "B") for rows in (3, 5)}
    images = list(frames.values())
    assert all(first != second for position, first in enumerate(images) for second in images[position + 1:])


def test_the_buttons_stay_inside_the_panel_and_the_5_row_accordion_fits_them_all():
    panel = QRectF(0, 0, WIDTH, 300)
    diagram = panel_rects(panel)[1]
    instrument = CATALOG.get("button-accordion")
    for rows in (3, 5):
        context = PanelContext(BUTTON_ACCORDION_VIEWER, instrument, "written", "C", theme.ACCENT.rgba(), "C", rows)
        places = button_places(context, panel)
        assert len(places) == len(button_accordion.load_buttons("C", rows))
        for center, radius in places.values():
            assert diagram.contains(center) and radius > 4
    assert accordion_geometry(diagram, "B", 5).background.width() > 0
    assert button_places(context, QRectF(0, 0, 30, 20)) == {}


def accordion_chords():
    """Right hand E4 G4 C5 over a C bass, then D5 over a G major chord on the left."""
    starts = np.array([0.5, 0.5, 1.0, 1.5, 2.0, 2.0, 2.0, 2.0])
    pitches = np.array([parse_note(name) for name in ("E4", "C2", "G4", "C5", "D5", "G2", "B2", "D3")])
    return starts, starts + 0.4, pitches


def test_the_piano_accordion_splits_the_hands_by_the_treble_range_or_by_the_hands_editor():
    pitches = np.array([48, 60, 64, 55])
    assert left_hand_mask(pitches, None, 53).tolist() == [True, False, False, False]
    hands = np.array([HAND_LEFT, HAND_RIGHT, HAND_RIGHT, HAND_LEFT])
    assert left_hand_mask(pitches, hands, 53).tolist() == [True, False, False, True]
    # Only one hand marked: the treble range decides.
    assert left_hand_mask(pitches, np.full(4, HAND_RIGHT), 53).tolist() == [True, False, False, False]


def test_the_piano_accordion_line_lights_keys_on_the_right_and_one_bass_button_per_chord():
    instrument = CATALOG.get("piano-accordion")
    line = build_piano_accordion_line(*accordion_chords(), instrument)
    assert len(line) == 4 and line.uncovered == 0
    left = [(note.button, note.sounding) for step in line.steps for note in step.notes if note.is_left]
    assert left == [(stradella.StradellaButton(stradella.ROW_BASS, stradella.C_COLUMN), parse_note("C2")),
                    (stradella.StradellaButton(stradella.ROW_MAJOR, stradella.C_COLUMN + 1), parse_note("G2"))]
    right = [note.shown for step in line.steps for note in step.notes if not note.is_left]
    assert right == [parse_note(name) for name in ("E4", "G4", "C5", "D5")]
    # A melody above the treble keyboard is shifted down by octaves into it.
    high = build_piano_accordion_line(np.array([0.0]), np.array([0.5]), np.array([parse_note("A7")]), instrument)
    note = high.steps[0].notes[0]
    assert instrument.range_low <= note.shown <= instrument.range_high and note.octaves < 0
    assert stradella_label(left[1][0]) == "GM" and stradella_button_text(left[1][0]) == "Major chord G"


def test_the_piano_accordion_lane_has_a_row_per_hand_part_and_rings_on_keys_and_buttons():
    instrument = CATALOG.get("piano-accordion")
    line = build_piano_accordion_line(*accordion_chords(), instrument)
    context = PanelContext(PIANO_ACCORDION_VIEWER, instrument, "written", "C", theme.ACCENT.rgba())
    lane = build_lane_notes(PIANO_ACCORDION_VIEWER, line, context)
    assert [row.group for row in lane.rows] == [0, 1, 1, 1]
    notes = [note for step in line.steps for note in step.notes]
    assert lane.row_indexes.tolist() == [0 if not note.is_left else (2 if note.button.row == "bass" else 3)
                                         for note in notes]
    assert {label for label, note in zip(lane.labels, notes, strict=True) if note.is_left} == {"C", "GM"}
    assert set(lane.colors) == {theme.RIGHT_HAND.rgba(), theme.LEFT_HAND.rgba()}
    targets = build_ring_targets(PIANO_ACCORDION_VIEWER, line, context)
    places = button_places(context, QRectF(0, 0, WIDTH, 360))
    assert set(targets.places) <= set(places)
    assert sum(1 for place in places if place[0] == "right") == instrument.range_high - instrument.range_low + 1
    assert sum(1 for place in places if place[0] != "right") == len(stradella.ROWS) * stradella.COLUMN_COUNT
    diagram = panel_rects(QRectF(0, 0, WIDTH, 360))[1]
    assert all(diagram.contains(center) for center, _ in places.values())


def test_the_piano_accordion_frame_changes_with_the_lit_hand():
    instrument = CATALOG.get("piano-accordion")
    line = build_piano_accordion_line(*accordion_chords(), instrument)
    result = OffscreenFingering(PIANO_ACCORDION_VIEWER)
    result.set_line(line, PanelContext(PIANO_ACCORDION_VIEWER, instrument, "written", "C", theme.ACCENT.rgba()), True)
    frames = [render_frame(QuadFrame(result), WIDTH, HEIGHT, time) for time in (0.6, 1.1, 2.1)]
    assert all(first != second for position, first in enumerate(frames) for second in frames[position + 1:])
