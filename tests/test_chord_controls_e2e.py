"""The chord controls of the Notes view with real clicks: reading the chords from the audio, source, style and
simplified, with the right click that goes back to the default, what is saved in view.json and what is restored on
reopening."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_mix_ui_e2e import right_click
from test_notes_view_e2e import D_MAJOR_NOTES, make_kind_work, view_file
from test_staff_pane import click_header, open_work, window  # noqa: F401

from zapada.chords.document import ChordsDocument, ChordSegment, ExpandedSegment, write_chords_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english", "process_pool")

LEFT = Qt.MouseButton.LeftButton
# C major in 5 s blocks: C, Am, F, G.
PROGRESSION = [("C", 0, ""), ("Am", 9, "m"), ("F", 5, ""), ("G", 7, "")]


def write_chords(root: Path) -> None:
    paths = WorkPaths(root)
    paths.analysis_dir.mkdir(parents=True, exist_ok=True)
    segments = [ChordSegment(index * 5.0, index * 5.0 + 5.0, symbol, pitch_class, None, suffix)
                for index, (symbol, pitch_class, suffix) in enumerate(PROGRESSION)]
    # The expanded level: the Am of the second block gets its added ninth in its second half.
    expanded = [ExpandedSegment(**vars(segment), general=index) for index, segment in enumerate(segments)]
    expanded[1:2] = [ExpandedSegment(5.0, 7.5, "Am", 9, None, "m", 1, False),
                     ExpandedSegment(7.5, 10.0, "Amadd9", 9, None, "madd9", 1, False)]
    write_chords_file(paths.chords_file, ChordsDocument("C major", 440.0, segments, expanded))


def open_notes_view(qtbot, window, root: Path):
    open_work(qtbot, window, root)
    click_header(window, "score")
    return window.work_view.score_view.notes_view


def shown_chord(notes_view, seconds: float) -> str:
    notes_view.update_time(seconds)
    return notes_view.poster.symbol_label.text()


def test_the_analyze_button_asks_for_the_chords_stage_and_goes_away_with_the_file(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "work", "audio", notes=D_MAJOR_NOTES)
    notes_view = open_notes_view(qtbot, window, root)
    controls = notes_view.chord_controls
    assert controls.analyze_button.isVisible() and not controls.source_control.isVisible()
    requests = []
    window.work_view.task_requested.disconnect()
    window.work_view.task_requested.connect(requests.append)
    QTest.mouseClick(controls.analyze_button, LEFT)
    assert [request.stages for request in requests] == [("chords",)]
    write_chords(root)
    window.work_view.load_harmony()
    assert not controls.analyze_button.isVisible() and controls.source_control.isVisible()


def test_style_simplified_and_source_change_the_chord_save_and_reset_with_right_click(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "work", "audio", notes=D_MAJOR_NOTES)
    write_chords(root)
    notes_view = open_notes_view(qtbot, window, root)
    controls = notes_view.chord_controls
    assert shown_chord(notes_view, 6.0) == "Am"

    QTest.mouseClick(controls.style_control.button("degrees"), LEFT)
    assert shown_chord(notes_view, 6.0) == "vi" and view_file(root).chord_style == "degrees"
    QTest.mouseClick(controls.style_control.button("both"), LEFT)
    assert shown_chord(notes_view, 6.0) == "Am · vi"
    right_click(controls.style_control)
    assert shown_chord(notes_view, 6.0) == "Am" and view_file(root).chord_style == "names"

    QTest.mouseClick(controls.simplified_check, LEFT)
    assert view_file(root).is_chord_simplified
    right_click(controls.simplified_check)
    assert not view_file(root).is_chord_simplified

    QTest.mouseClick(controls.source_control.button("notes"), LEFT)
    assert view_file(root).chord_source == "notes"
    assert shown_chord(notes_view, 1.0) != "C"
    right_click(controls.source_control)
    assert view_file(root).chord_source == "audio" and shown_chord(notes_view, 1.0) == "C"


def test_the_expanded_chip_shows_the_colors_saves_the_level_and_resets_with_right_click(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "work", "audio", notes=D_MAJOR_NOTES)
    write_chords(root)
    notes_view = open_notes_view(qtbot, window, root)
    controls = notes_view.chord_controls
    assert controls.expanded_check.isVisible() and not controls.expanded_check.isChecked()
    assert shown_chord(notes_view, 8.0) == "Am"

    QTest.mouseClick(controls.expanded_check, LEFT)
    assert shown_chord(notes_view, 8.0) == "Amadd9" and shown_chord(notes_view, 6.0) == "Am"
    assert view_file(root).is_chord_expanded
    # The multitrack chords menu follows the level chosen here.
    assert window.work_view.multitrack.view.chord_expanded_action.isChecked()

    right_click(controls.expanded_check)
    assert shown_chord(notes_view, 8.0) == "Am" and not view_file(root).is_chord_expanded
    assert not window.work_view.multitrack.view.chord_expanded_action.isChecked()


def test_the_chosen_options_come_back_when_the_work_is_reopened(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "work", "audio", notes=D_MAJOR_NOTES)
    write_chords(root)
    notes_view = open_notes_view(qtbot, window, root)
    QTest.mouseClick(notes_view.chord_controls.style_control.button("degrees"), LEFT)
    QTest.mouseClick(notes_view.chord_controls.simplified_check, LEFT)
    open_work(qtbot, window, root)
    assert notes_view.chord_controls.options() == ("audio", "degrees", True)
    assert shown_chord(notes_view, 6.0) == "vi"
