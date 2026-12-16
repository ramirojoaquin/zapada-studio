"""String viewers with real clicks on the whole window: choosing
the part in the Part menu, the viewer in the Viewer menu (the native one first), seeing the notes placed on the strings
and
changing their options from the bar (with a right click to go back to the default); the options come back on reopening
the work.

It uses the window and the synthetic band work of test_stage_e2e (simulated mix player: nothing opens a
sound device)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox
from test_stage_e2e import (  # noqa: F401
    BASS_NOTES,
    HEADER,
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
    window,
)
from ui_clicks import reveal, right_click

from zapada.chords.document import ChordsDocument, ChordSegment, write_chords_file
from zapada.instruments.catalog import load_catalog
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")
# Room for the whole bar of the widest viewer (the ukulele with its Notes option, as in test_layout_fit_e2e): these
# tests click the bar's options, and text is wider on Windows, where at 1600 px some of them went to the More menu
# (test_layout_fit_e2e covers that menu).
WIDE_WINDOW_SIZE = (2000, 1000)

# A minor and C major open, strummed 2 times each.
GUITAR_CHORDS = [[45, 52, 57, 60, 64], [48, 52, 55, 60, 64]]
GUITAR_NOTES = [{"pitch": pitch, "start": 0.5 + 0.5 * stroke, "end": 0.9 + 0.5 * stroke, "velocity": 90, "hand": None}
                for stroke, chord in enumerate([GUITAR_CHORDS[0]] * 2 + [GUITAR_CHORDS[1]] * 2) for pitch in chord]


@pytest.fixture(autouse=True)
def wide_window(window):
    window.resize(*WIDE_WINDOW_SIZE)


def make_strings_work(root: Path) -> Path:
    make_band_work(root, has_bass_notes=True)
    write_notes_file(root / "Transcription" / "midi" / "track-guitar.notes.json", "track-guitar", GUITAR_NOTES, [])
    return root


def choose_viewer(qtbot, window, viewer: str, current: str) -> None:
    click(bar(window, current).viewer_button)
    menu = window.work_view.stage_slots.viewer_menu
    click_menu_action(qtbot, menu, menu.action_for(viewer))


def choose_in_combo(combo: QComboBox, data: str) -> None:
    """Opens the list with a click and goes down with the arrows to the option (as in the tablature of
    test_stage_e2e)."""
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    steps = combo.findData(data) - combo.currentIndex() if combo.findData(data) >= 0 else 0
    key = Qt.Key.Key_Down if steps > 0 else Qt.Key.Key_Up
    for _ in range(abs(steps)):
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)


def choose_index(combo: QComboBox, index: int) -> None:
    click(combo)
    popup = combo.view()
    steps = index - combo.currentIndex()
    key = Qt.Key.Key_Down if steps > 0 else Qt.Key.Key_Up
    for _ in range(abs(steps)):
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)


def sounding_pitches(widget) -> list[int]:
    notes = widget.scene.notes
    return [widget.scene.tuning[string] + fret - 12 * octaves
            for string, fret, octaves in zip(notes.strings, notes.frets, notes.octaves, strict=True)]


def test_the_bass_shows_in_its_viewer_with_note_finger_and_chord(qtbot, window, tmp_path):
    root = make_strings_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["bass"])
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    assert menu.actions()[0].data() == "bass-4-string"
    assert menu.actions()[0].text() == "Bass (its own viewer)"
    click_menu_action(qtbot, menu, menu.action_for("bass-4-string"))
    assert stage.shown_viewers() == ("bass-4-string",)
    assert bar(window, "bass-4-string").viewer_button.text() == "Bass"
    widget = stage.strings.canvases["bass-4-string"]
    qtbot.waitUntil(lambda: len(widget.scene.notes) == len(BASS_NOTES), timeout=15000)
    assert widget.isVisible() and widget.scene.tuning == (28, 33, 38, 43)
    assert sounding_pitches(widget) == [note["pitch"] for note in BASS_NOTES]
    # The bass harmony is the main source of the work (the separated piano).
    assert len(widget.scene.harmony) == 2
    view.controller.set_transpose(2)
    assert sounding_pitches(widget) == [note["pitch"] + 2 for note in BASS_NOTES]
    view.controller.set_transpose(0)
    options = stage.strings.option_widgets["bass-4-string"]
    # Whether the bar shows them inline or folded in a panel, the bass has a tuning and no capo.
    assert options.capo_combo.isHidden() and not options.tuning_combo.isHidden()
    click(options.labels_control.button("notes"))
    assert widget.labels == "notes"
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options["bass-4-string"]["labels"] == "notes"
    right_click(options.labels_control)
    assert widget.labels == "fingers" and options.labels_control.current() == "fingers"


def test_the_guitar_with_capo_and_compact_returns_on_reopening(qtbot, window, tmp_path):
    root = make_strings_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["guitar"])
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    assert menu.actions()[0].text() == "Guitar (its own viewer)"
    click_menu_action(qtbot, menu, menu.action_for("guitar"))
    widget = stage.strings.canvases["guitar"]
    qtbot.waitUntil(lambda: len(widget.scene.notes) == len(GUITAR_NOTES), timeout=15000)
    notes = widget.scene.notes
    # A minor open: x02210 with fingers 2, 3 and 1.
    first = list(notes.event_notes(0))
    assert [(int(notes.strings[i]), int(notes.frets[i]), int(notes.fingers[i])) for i in first] == [
        (1, 0, 0), (2, 2, 2), (3, 2, 3), (4, 1, 1), (5, 0, 0)]
    options = stage.strings.option_widgets["guitar"]
    assert options.instrument_combo.currentData() == "guitar"
    choose_index(options.capo_combo, 2)
    assert widget.scene.capo == 2
    # With a capo on 2 the open strings sound on fret 2: nothing is left below.
    assert int(widget.scene.notes.frets.min()) >= 2
    assert sounding_pitches(widget) == [note["pitch"] for note in GUITAR_NOTES]
    choose_in_combo(options.tuning_combo, "Drop D")
    assert widget.scene.tuning[0] == 38
    click(options.chord_button)
    assert not widget.is_chord_shown and widget.panel_width() == 0 and widget.lane_rect() is not None
    click(options.lane_button)
    assert widget.shows_compact() and widget.lane_rect() is None
    view.close_work()
    open_work_in_part(qtbot, window, root, "guitar")
    assert stage.slots == (StageSlot("guitar", "guitar"),)
    qtbot.waitUntil(lambda: len(widget.scene.notes) == len(GUITAR_NOTES), timeout=15000)
    assert widget.scene.capo == 2 and widget.shows_compact()
    assert not options.chord_button.isChecked() and not options.lane_button.isChecked()
    assert options.capo_combo.currentIndex() == 2 and options.tuning_combo.currentData() == "Drop D"
    window.actions_by_id["toggle_compact_strings"].trigger()
    assert not widget.shows_compact() and options.chord_button.isChecked() and options.lane_button.isChecked()
    right_click(options.capo_combo)
    assert widget.scene.capo == 0 and options.capo_combo.currentIndex() == 0


def test_the_ukulele_strums_the_chords_and_reads_on_another_instrument(qtbot, window, tmp_path):
    root = make_strings_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["guitar"])
    choose_viewer(qtbot, window, "ukulele", "piano")
    # With a part open the route and the X take up the viewer bar: with the sidebar open the last options
    # of the ukulele go to the More menu (test_layout_fit_e2e); it is closed to use them in the bar.
    sidebar = view.sidebar
    if not sidebar.is_collapsed():
        click(sidebar._buttons[sidebar.current_page()])
    assert sidebar.is_collapsed()
    widget = stage.strings.canvases["ukulele"]
    qtbot.waitUntil(lambda: len(widget.scene.notes) > 0, timeout=15000)
    assert widget.lane == "strum" and len(widget.scene.strums) == 4
    assert widget.scene.strums.is_down[0]
    options = stage.strings.option_widgets["ukulele"]
    qtbot.waitUntil(options.pattern_combo.isVisible, timeout=3000)
    notes = stage.notes_options["ukulele"]
    # The ukulele opens in Roll; Strum (its own lane, kept) and Tab are the other choices of the same control.
    assert notes.control.current() == "scroll" and notes.variant == "strum" and options.pattern_combo.isEnabled()
    choose_index(options.pattern_combo, 1)
    assert widget.scene.strums.is_down.all()
    reveal(notes.control.button("own:tablature"))
    click(notes.control.button("own:tablature"))
    assert widget.lane == "tablature" and not options.pattern_combo.isEnabled()
    assert notes.control.button("own:tablature").isChecked()
    # the mandolin and the charango use this viewer with their profile.
    choose_in_combo(options.instrument_combo, "charango")
    assert widget.scene.tuning == load_catalog().get("charango").strings
    assert all(widget.scene.tuning[string] + fret == pitch for string, fret, pitch in
               zip(widget.scene.notes.strings, widget.scene.notes.frets, widget.scene.notes.pitches, strict=True))
    right_click(options.instrument_combo)
    assert widget.scene.tuning == load_catalog().get("ukulele").strings


def test_the_violin_reads_the_bass_with_position_and_finger_and_reports_the_octave(qtbot, window, tmp_path):
    root = make_strings_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["bass"])
    choose_viewer(qtbot, window, "violin", "piano")
    assert bar(window, "violin").viewer_button.text() == "Bowed strings"
    widget = stage.strings.canvases["violin"]
    qtbot.waitUntil(lambda: len(widget.scene.notes) == len(BASS_NOTES), timeout=15000)
    assert "Octave shift +" in bar(window, "violin").notice_label.text()
    assert set(widget.scene.notes.fingers.tolist()) <= {0, 1, 2, 3, 4}
    options = stage.strings.option_widgets["violin"]
    assert options.tuning_combo.isHidden() and options.capo_combo.isHidden()
    choose_in_combo(options.instrument_combo, "cello")
    assert widget.scene.tuning == load_catalog().get("cello").strings
    choose_index(options.position_combo, 3)
    assert view.strings.settings_of("violin").position == 3
    assert options.position_combo.currentIndex() == 3 and options.position_combo.currentText() == "3rd position"
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options["violin"]["instrument"] == "cello"


def test_the_capo_button_suggests_the_fret_and_a_right_click_removes_it(qtbot, window, tmp_path):
    root = make_strings_work(tmp_path / "band")
    paths = WorkPaths(root)
    paths.analysis_dir.mkdir(parents=True, exist_ok=True)
    # C, Am, F and G: the F needs a barre; with fret 5 they become G, Em, C and D, all open.
    progression = [("C", 0, ""), ("Am", 9, "m"), ("F", 5, ""), ("G", 7, "")]
    segments = [ChordSegment(index * 5.0, index * 5.0 + 5.0, symbol, root_class, None, suffix)
                for index, (symbol, root_class, suffix) in enumerate(progression)]
    write_chords_file(paths.chords_file, ChordsDocument("C major", 440.0, segments))
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["guitar"])
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click_menu_action(qtbot, menu, menu.action_for("guitar"))
    widget = stage.strings.canvases["guitar"]
    qtbot.waitUntil(lambda: len(widget.scene.notes) == len(GUITAR_NOTES), timeout=15000)
    options = stage.strings.option_widgets["guitar"]
    reveal(options.suggest_capo_button)
    assert options.suggest_capo_button.isEnabled()
    assert "G Em C D" in options.suggest_capo_button.toolTip()
    click(options.suggest_capo_button)
    assert widget.scene.capo == 5 and options.capo_combo.currentIndex() == 5
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).chord_capo == 5
    right_click(options.suggest_capo_button)
    assert widget.scene.capo == 0 and options.capo_combo.currentIndex() == 0


# A low note while a very high one comes next, a chord and a fast passage: the cases that pushed the neck window away
# from a sounding note.
WIDE_NOTES = [{"pitch": pitch, "start": start, "end": start + length, "velocity": 90, "hand": None}
              for pitch, start, length in [(50, 0.5, 1.0), (84, 1.2, 0.8), (52, 2.2, 0.2), (55, 2.4, 0.2),
                                           (57, 2.6, 0.2), (45, 3.0, 1.0), (47, 3.0, 1.0), (86, 4.2, 0.6)]]


def test_the_guitar_lights_the_alternatives_only_with_their_main_note_while_seeking(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band", has_bass_notes=True)
    write_notes_file(root / "Transcription" / "midi" / "track-guitar.notes.json", "track-guitar", WIDE_NOTES, [])
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["guitar"])
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click_menu_action(qtbot, menu, menu.action_for("guitar"))
    widget = stage.strings.canvases["guitar"]
    qtbot.waitUntil(lambda: len(widget.scene.notes) == len(WIDE_NOTES), timeout=15000)
    seen = 0
    for seconds in [0.6, 1.0, 1.4, 2.3, 2.5, 2.7, 3.2, 4.4, 1.0, 0.7]:
        view.controller.seek(seconds)
        qtbot.waitUntil(lambda: abs(widget.clock.now() - seconds) < 0.05, timeout=5000)
        widget.grab()
        state = widget.lit_state(widget.clock.now())
        lit = {int(index) for index in state.sounding}
        assert lit
        for index in lit:
            assert widget.is_main_visible(state.board.first_fret, state.board.count, index)
        for place in state.alternatives:
            seen += 1
            assert place.main in lit
    assert seen > 0
