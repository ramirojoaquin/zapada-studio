"""The layout of the lane piano roll without drawing: pitch to height, time to x, the blocks, where the fingering and
the note name go, the next note of each line, the names on the edge, the staff lines, the bar grid, which note is under
the pointer, the harmonic number and the tooltip; and the notes each lane viewer gives the roll."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.roll_lane import (
    BLOCK_PADDING,
    DARK_INK,
    LABELED_BLOCK_HEIGHT,
    LIGHT_INK,
    NAME_GAP,
    SCROLL,
    RollLane,
    block_height,
    block_rects,
    block_text,
    build_roll_lane_notes,
    edge_label_pitches,
    grid_times,
    ink_for,
    label_x,
    name_x,
    next_block_left,
    next_positions,
    note_at,
    pitch_top,
    staff_line_pitches,
    time_x,
)
from zapada.app.viewers.strings.tablature import describe_finger, describe_fret, string_roll_labels
from zapada.app.viewers.winds.fingering_diagrams import PanelContext, direction_color
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    HARMONICA_VIEWER,
    HARMONICS_ON,
    OPTION_HARMONICS,
    PITCH_CONCERT,
    PITCH_WRITTEN,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    build_bandoneon_line,
    build_brass_line,
)
from zapada.app.viewers.winds.fingering_viewers import (
    FingeringRow,
    build_fingering,
    build_fingering_roll_notes,
    describe_fingering,
)
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import format_note, parse_note

CATALOG = load_catalog()


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def melody(*names: str, first: float = 1.0, step: float = 0.5):
    starts = first + np.arange(len(names)) * step
    return starts, starts + step * 0.9, np.array([parse_note(name) for name in names])


def brass_row(name: str, viewer: str, instrument_id: str, *notes: str, pitch_mode: str = PITCH_WRITTEN):
    instrument = CATALOG.get(instrument_id)
    context = PanelContext(viewer, instrument, pitch_mode, "C", theme.ACCENT.rgba())
    return FingeringRow(name, build_brass_line(*melody(*notes), instrument), context)


def test_a_higher_pitch_is_higher_and_each_semitone_is_one_row():
    tops = pitch_top([72, 71, 60], high=72, plot_top=10.0, row_height=8.0)
    assert tops.tolist() == [10.0, 18.0, 106.0]


def test_time_moves_right_at_the_window_scale():
    assert time_x([2.0, 3.5], window_start=2.0, plot_left=40.0, seconds_to_x=100.0).tolist() == [40.0, 190.0]


def test_a_block_with_a_fingering_is_tall_enough_for_its_text():
    assert block_height(7.0, has_labels=False) == 6.0
    assert block_height(7.0, has_labels=True) == LABELED_BLOCK_HEIGHT
    assert block_height(30.0, has_labels=True) == 29.0


def test_each_block_spans_its_length_centered_on_its_row():
    plot = QRectF(40, 0, 800, 200)
    rects = block_rects([1.0, 2.0], [1.5, 2.001], [64, 62], plot, window_start=1.0, seconds_to_x=100.0, high=64,
                        row_height=10.0, height=14.0)
    assert rects[0].tolist() == pytest.approx([40.0, -2.0, 49.0, 14.0])
    # A very short note keeps a visible width; the lower note sits two rows below.
    assert rects[1].tolist() == pytest.approx([140.0, 18.0, 2.0, 14.0])


def test_the_fingering_goes_inside_only_if_it_fits():
    assert label_x(100.0, 40.0, 20.0) == 100.0 + BLOCK_PADDING
    assert label_x(100.0, 25.0, 20.0) is None


def test_the_note_name_goes_beside_only_if_it_fits_before_the_next_block():
    assert name_x(100.0, 200.0, 20.0) == 100.0 + NAME_GAP
    assert name_x(100.0, 120.0, 20.0) is None


def test_the_room_for_the_name_ends_at_the_next_block_that_shares_its_height():
    rects = np.array([[0, 10, 50, 14], [80, 18, 30, 14], [60, 40, 20, 14], [120, 10, 10, 14]], dtype=np.float64)
    # The block of the row below overlaps the first one in height; the one further down does not.
    assert next_block_left(rects, 0, 500.0) == 80.0
    assert next_block_left(rects, 2, 500.0) == 500.0
    assert next_block_left(rects, 3, 100.0) == 100.0


def test_the_next_note_of_each_line_is_the_first_one_after_now():
    starts = np.array([0.0, 1.0, 1.2, 2.0, 3.0])
    lines = np.array([0, 0, 1, 1, 0])
    assert next_positions(starts, lines, 0.5).tolist() == [1, 2]
    assert next_positions(starts, lines, 2.5).tolist() == [4]
    assert next_positions(starts, lines, 9.0).tolist() == []


def test_the_edge_names_the_notes_in_sight_first_without_overlapping():
    # Rows of 4 px and labels of 10: two names at least 3 semitones apart.
    assert edge_label_pitches([62, 63, 67, 48, 60, 72, 99], low=50, high=80, row_height=4.0) == [62, 67, 72]


def test_the_staff_lines_are_those_inside_the_range():
    assert staff_line_pitches(60, 72).tolist() == [64, 67, 71]
    assert staff_line_pitches(30, 42).tolist() == []


def test_the_grid_has_the_bars_and_the_beats_between_them():
    bars, beats = grid_times(np.array([0.0, 2.0, 4.0]), 0.0, 4.0)
    assert bars.tolist() == pytest.approx([0.0, 2.0, 4.0])
    assert beats.tolist() == pytest.approx([0.5, 1.0, 1.5, 2.5, 3.0, 3.5])


def test_the_note_under_the_pointer_is_the_top_one():
    rects = np.array([[0, 0, 50, 10], [40, 0, 50, 10], [200, 0, 10, 10]], dtype=np.float64)
    assert note_at(rects, 45, 5) == 1
    assert note_at(rects, 10, 5) == 0
    assert note_at(rects, 120, 5) == -1
    assert note_at(np.zeros((0, 4)), 1, 1) == -1


def test_the_text_on_a_block_contrasts_with_its_color():
    assert ink_for(QColor("#fa9b1d")) == DARK_INK
    assert ink_for(QColor("#202020")) == LIGHT_INK


def test_the_harmonic_number_is_added_only_when_asked_and_known():
    assert block_text("1-3", 4, show_harmonics=True) == "1-3 h4"
    assert block_text("1-3", 4, show_harmonics=False) == "1-3"
    assert block_text("1-3", 0, show_harmonics=True) == "1-3"
    assert block_text("", 4, show_harmonics=True) == ""


def test_the_tooltip_says_the_note_its_line_its_fingering_harmonic_and_length():
    lane = RollLane("test")
    lane.note_name = format_note
    lane.fingering_text = lambda label, _detail: describe_fingering(VALVES_VIEWER, label, "")
    lane.set_notes(build_roll_lane_notes([1.0], [1.75], [62], [1], (theme.ACCENT, theme.ACCENT), labels=["1-3"],
                                         harmonics=[3], titles=("Trumpet 1", "Trumpet 2")))
    assert lane.tooltip_text(0).split("\n") == [format_note(62), "Trumpet 2", "Valves 1-3", "Harmonic 3",
                                                "Lasts 0.75 s"]


def test_the_note_at_a_point_follows_the_block_drawn_in_scroll():
    lane = RollLane("test")
    lane.set_mode(SCROLL)
    lane.set_notes(build_roll_lane_notes([1.0, 3.0], [2.0, 4.0], [60, 67], [0, 0], (theme.ACCENT,)))
    rect = QRectF(0, 0, 800, 200)
    plot, _row_height, _start, _scale, positions, rects = lane._scroll_geometry(rect, 2.0, 8.0)
    for position, block in zip(positions, rects, strict=True):
        center = (block[0] + block[2] / 2, block[1] + block[3] / 2)
        assert lane.note_at_point(*center, rect, 2.0, 8.0) == position
    assert lane.note_at_point(plot.left() + 1, plot.bottom() - 1, rect, 2.0, 8.0) == -1


def test_the_trumpet_section_gives_one_named_line_per_row_at_the_written_pitch():
    first = brass_row("Trumpet 1", VALVES_VIEWER, "trumpet-bb", "C4", "D4")
    second = brass_row("Trumpet 2", VALVES_VIEWER, "trumpet-bb", "A3")
    notes = build_fingering_roll_notes(VALVES_VIEWER, (first, second))
    assert notes.titles == ("Trumpet 1", "Trumpet 2") and len(notes.tones) == 2
    assert notes.lines.tolist() == [0, 1, 0]
    # Real C4 on the Bb trumpet is written D4 with valves 1 and 3.
    assert int(notes.pitches[0]) == parse_note("D4") and notes.labels[0] == "1-3"
    assert all(harmonic > 0 for harmonic in notes.harmonics)
    concert = brass_row("Trumpet 1", VALVES_VIEWER, "trumpet-bb", "C4", pitch_mode=PITCH_CONCERT)
    assert int(build_fingering_roll_notes(VALVES_VIEWER, (concert,)).pitches[0]) == parse_note("C4")


def test_the_trombone_writes_the_slide_position_and_an_uncovered_note_stays_empty():
    row = brass_row("Trombone", SLIDE_VIEWER, "trombone-tenor", "A2", "C8")
    # C8 is above the range: it drops 3 octaves to C5, which has a slide position.
    assert build_fingering_roll_notes(SLIDE_VIEWER, (row,)).labels == ("2", "1")
    # A range narrower than an octave leaves a note that no octave fits uncovered.
    narrow = replace(CATALOG.get("trombone-tenor"), range_low=parse_note("E2"), range_high=parse_note("G2"))
    context = PanelContext(SLIDE_VIEWER, narrow, PITCH_WRITTEN, "C", theme.ACCENT.rgba())
    uncovered = FingeringRow("Trombone", build_brass_line(*melody("A2", "C4"), narrow), context)
    assert build_fingering_roll_notes(SLIDE_VIEWER, (uncovered,)).labels == ("", "")
    assert describe_fingering(SLIDE_VIEWER, "2", "") == "Slide position 2"
    assert describe_fingering(HARMONICA_VIEWER, "-4", "") == "Hole -4"


def test_the_bandoneon_gives_one_block_per_button_in_the_bellows_color():
    instrument = CATALOG.get("bandoneon")
    starts = np.array([1.0, 1.0, 1.0])
    pitches = np.array([parse_note(name) for name in ("C3", "E4", "G4")])
    line = build_bandoneon_line(starts, starts + 1.0, pitches, instrument)
    context = PanelContext(BANDONEON_VIEWER, instrument, PITCH_WRITTEN, "C", theme.ACCENT.rgba())
    notes = build_fingering_roll_notes(BANDONEON_VIEWER, (FingeringRow("Bandoneon", line, context),))
    chosen = [note.choice.chosen for step in line.steps for note in step.notes]
    assert len(notes) == 3 and sorted(notes.labels) == sorted(str(button.number) for button in chosen)
    assert set(notes.colors.tolist()) == {direction_color(button.direction).rgba() for button in chosen}
    assert describe_fingering(BANDONEON_VIEWER, "12", "") == "Button 12"


def test_the_harmonics_option_is_only_for_valves_and_slide():
    index = HandNoteIndex([{"pitch": parse_note("C4"), "start": 0.0, "end": 0.5, "velocity": 90, "hand": "R"}])
    options = {OPTION_HARMONICS: HARMONICS_ON}
    assert build_fingering(VALVES_VIEWER, index, "trumpet-bb", options, 0, theme.ACCENT).show_harmonics
    assert build_fingering(SLIDE_VIEWER, index, "trombone-tenor", options, 0, theme.ACCENT).show_harmonics
    assert not build_fingering(WOODWIND_VIEWER, index, "oboe", options, 0, theme.ACCENT).show_harmonics
    assert not build_fingering(VALVES_VIEWER, index, "trumpet-bb", {}, 0, theme.ACCENT).show_harmonics


def test_the_strings_write_the_fret_inside_and_name_the_string_in_the_tooltip():
    labels, details = string_roll_labels(np.array([5, 0]), np.array([3, 12]), 6)
    assert labels == ("3", "12") and details == ("1", "6")
    assert describe_fret("3", "1") == "String 1, fret 3"
    assert describe_finger("2", "4") == "String 4, finger 2"
