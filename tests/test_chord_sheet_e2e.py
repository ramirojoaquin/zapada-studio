"""Chord sheet with real clicks: it opens from the action and the palette, follows the transport, the capo,
the
style and the simplified option (with the right click of each one), highlights the verse that sounds and writes PDF,
text and ChordPro
(the resulting files are read). The file dialogs are replaced by a path; the chord engine does not run."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_multitrack_e2e import band_work, open_band_work, window  # noqa: F401

from zapada.app.dialogs import file_folders
from zapada.chords.document import ChordsDocument, ChordSegment, ExpandedSegment, write_chords_file
from zapada.score.beat_map import read_work_beat_map, write_beats_file
from zapada.structure.document import Section, StructureDocument, write_structure_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
PROGRESSION = [("C", 0, ""), ("Am", 9, "m"), ("F", 5, ""), ("G", 7, "")]


def syllable(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end, "is_interpolated": False}


def verse(start: float, end: float, words: list[list[dict]]) -> dict:
    return {"start": start, "end": end, "words": [
        {"text": "".join(part["text"] for part in parts), "start": parts[0]["start"], "end": parts[-1]["end"],
         "score": None, "syllables": parts} for parts in words]}


def write_sheet_files(root: Path, with_lyrics: bool = True) -> None:
    paths = WorkPaths(root)
    paths.analysis_dir.mkdir(parents=True, exist_ok=True)
    segments = [ChordSegment(index * 5.0, index * 5.0 + 5.0, symbol, pitch_class, None, suffix)
                for index, (symbol, pitch_class, suffix) in enumerate(PROGRESSION)]
    # The expanded level: the C of the first block gets its added ninth on the syllable "la".
    expanded = [ExpandedSegment(**vars(segment), general=index) for index, segment in enumerate(segments)]
    expanded[0:1] = [ExpandedSegment(0.0, 2.5, "C", 0, None, "", 0, False),
                     ExpandedSegment(2.5, 5.0, "Cadd9", 0, None, "add9", 0, False)]
    write_chords_file(paths.chords_file, ChordsDocument("C major", 440.0, segments, expanded))
    write_structure_file(paths.structure_file, StructureDocument(False, [
        Section(0.0, 10.0, "verse", "A", 1), Section(10.0, 20.0, "chorus", "B", 0)]))
    if with_lyrics:
        document = {"version": 1, "verses": [
            verse(0.0, 9.0, [[syllable("Ta", 0.0, 2.5), syllable("la", 2.5, 5.0), syllable("mon", 5.0, 9.0)]]),
            verse(10.0, 19.0, [[syllable("Dime", 10.0, 14.0)], [syllable("ya", 15.0, 19.0)]])]}
        paths.lyrics_file.parent.mkdir(parents=True, exist_ok=True)
        paths.lyrics_file.write_text(json.dumps(document), encoding="utf-8")


def open_sheet(qtbot, window, root: Path, with_lyrics: bool = True):
    write_sheet_files(root, with_lyrics)
    open_band_work(qtbot, window, root)
    window.actions_by_id["show_chord_sheet"].trigger()
    dialog = window.work_view.chord_sheet_dialog
    qtbot.waitUntil(lambda: bool(dialog.sheet), timeout=5000)
    return dialog


def choose_file(monkeypatch, path: Path) -> None:
    monkeypatch.setattr(file_folders.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *_arguments: (str(path), "")))


def right_click(widget) -> None:
    center = QPoint(widget.width() // 2, widget.height() // 2)
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center))


def saved_view(root: Path):
    return read_view_file(WorkPaths(root).transcription_dir / VIEW_FILE_NAME)


def test_the_action_opens_the_sheet_with_the_chords_over_the_syllables(qtbot, window, band_work):
    dialog = open_sheet(qtbot, window, band_work)
    assert dialog.isVisible()
    assert dialog.chordpro_of_sheet().splitlines()[2:] == [
        "", "{start_of_verse: Verse 1}", "[C]Tala[Am]mon", "{end_of_verse}", "", "{start_of_chorus: Chorus}",
        "[F]Dime [G]ya", "{end_of_chorus}"]
    assert "C   Am\nTalamon" in dialog.text_of_sheet()


def test_the_sheet_has_the_bars_of_the_ruler(qtbot, window, band_work):
    """Without a score, the bars of the sheet are those of the beat map, like the ruler and the metronome; not a fixed
    grid of 2 s, which drifts off the bars of a song at any other tempo."""
    paths = WorkPaths(band_work)
    paths.analysis_dir.mkdir(parents=True, exist_ok=True)
    beats = [0.5 + 0.6 * index for index in range(40)]
    write_beats_file(paths.beats_file, beats, beats[::4])
    dialog = open_sheet(qtbot, window, band_work)
    expected = read_work_beat_map(paths.beats_file, paths.structure_file).downbeats
    assert list(dialog.source.bar_starts) == pytest.approx(expected)
    assert list(dialog.source.bar_starts) == list(window.work_view.detected_bar_starts())


def test_the_palette_offers_the_sheet(qtbot, window, band_work):
    write_sheet_files(band_work)
    open_band_work(qtbot, window, band_work)
    commands = {command.command_id: command for command in window.work_view.harmony_palette_commands()}
    commands["harmony:sheet"].run()
    assert window.work_view.chord_sheet_dialog.isVisible()


def test_transposing_the_work_transposes_the_sheet(qtbot, window, band_work):
    dialog = open_sheet(qtbot, window, band_work)
    window.work_view.controller.set_transpose(2)
    assert dialog.semitones == 2 and "2" in dialog.transpose_label.text()
    assert "[D]Tala[Bm]mon" in dialog.chordpro_of_sheet()
    window.work_view.controller.set_transpose(0)
    assert "[C]Tala[Am]mon" in dialog.chordpro_of_sheet()


def test_the_capo_stepper_writes_the_shapes_and_the_right_click_resets_it(qtbot, window, band_work):
    dialog = open_sheet(qtbot, window, band_work)
    for _ in range(2):
        QTest.mouseClick(dialog.capo_stepper.plus_button, LEFT)
    assert dialog.capo == 2 and dialog.capo_stepper.value_label.text() == "2"
    chordpro = dialog.chordpro_of_sheet()
    assert "{capo: 2}" in chordpro and "[Bb]Tala[Gm]mon" in chordpro
    right_click(dialog.capo_stepper)
    assert dialog.capo == 0 and "{capo" not in dialog.chordpro_of_sheet()


def test_the_style_and_simplified_controls_follow_and_save_the_work_options(qtbot, window, band_work):
    dialog = open_sheet(qtbot, window, band_work)
    QTest.mouseClick(dialog.style_control.button("degrees"), LEFT)
    assert "[I]Tala[vi]mon" in dialog.chordpro_of_sheet()
    assert saved_view(band_work).chord_style == "degrees"
    right_click(dialog.style_control)
    assert dialog.style == "names" and "[C]Tala[Am]mon" in dialog.chordpro_of_sheet()
    QTest.mouseClick(dialog.simplified_check, LEFT)
    assert dialog.is_simplified and saved_view(band_work).is_chord_simplified
    right_click(dialog.simplified_check)
    assert not dialog.is_simplified
    window.work_view.score_view.notes_view.chord_controls.choose_style("both")
    assert dialog.style == "both"


def test_the_expanded_control_shows_the_colors_in_the_sheet_and_its_exports_and_resets(qtbot, window, band_work,
                                                                                       tmp_path, monkeypatch):
    dialog = open_sheet(qtbot, window, band_work)
    assert dialog.expanded_check.isVisible() and "[C]Tala[Am]mon" in dialog.chordpro_of_sheet()
    QTest.mouseClick(dialog.expanded_check, LEFT)
    assert dialog.is_expanded and saved_view(band_work).is_chord_expanded
    assert "[C]Ta[Cadd9]la[Am]mon" in dialog.chordpro_of_sheet()
    assert "Cadd9" in dialog.text_of_sheet()
    # The Notes view follows the level chosen in the sheet.
    assert window.work_view.score_view.notes_view.chord_controls.expanded_check.isChecked()
    right_click(dialog.expanded_check)
    assert not dialog.is_expanded and not saved_view(band_work).is_chord_expanded
    assert "[C]Tala[Am]mon" in dialog.chordpro_of_sheet()


def test_the_playing_verse_is_highlighted(qtbot, window, band_work):
    dialog = open_sheet(qtbot, window, band_work)
    window.work_view.controller.seek(12.0)
    qtbot.waitUntil(lambda: dialog.playing_line == (1, 0), timeout=3000)
    assert dialog.canvas.playing_line == (1, 0)
    window.work_view.controller.seek(1.0)
    qtbot.waitUntil(lambda: dialog.playing_line == (0, 0), timeout=3000)


def test_exporting_writes_the_pdf_the_text_and_the_chordpro(qtbot, window, band_work, tmp_path, monkeypatch):
    dialog = open_sheet(qtbot, window, band_work)
    choose_file(monkeypatch, tmp_path / "sheet.pdf")
    QTest.mouseClick(dialog.pdf_button, LEFT)
    pdf = (tmp_path / "sheet.pdf").read_bytes()
    assert pdf.startswith(b"%PDF") and b"/Type /Page" in pdf
    choose_file(monkeypatch, tmp_path / "sheet.txt")
    QTest.mouseClick(dialog.text_button, LEFT)
    assert "Talamon" in (tmp_path / "sheet.txt").read_text(encoding="utf-8")
    choose_file(monkeypatch, tmp_path / "sheet")
    QTest.mouseClick(dialog.chordpro_button, LEFT)
    chordpro = (tmp_path / "sheet.cho").read_text(encoding="utf-8")
    assert chordpro.startswith("{title: ") and "[C]Tala[Am]mon" in chordpro
    assert dialog.last_error == "" and "sheet.cho" in dialog.status_label.text()


def test_a_work_without_lyrics_shows_the_chords_by_bar(qtbot, window, band_work, tmp_path, monkeypatch):
    dialog = open_sheet(qtbot, window, band_work, with_lyrics=False)
    choose_file(monkeypatch, tmp_path / "compases.cho")
    QTest.mouseClick(dialog.chordpro_button, LEFT)
    chordpro = (tmp_path / "compases.cho").read_text(encoding="utf-8")
    assert "{start_of_grid}" in chordpro and "| C | C | C Am | Am |" in chordpro
    assert "{start_of_chorus: Chorus}" in chordpro


def test_cancelling_the_file_dialog_writes_nothing(qtbot, window, band_work, tmp_path, monkeypatch):
    dialog = open_sheet(qtbot, window, band_work)
    monkeypatch.setattr(file_folders.QFileDialog, "getSaveFileName", staticmethod(lambda *_arguments: ("", "")))
    QTest.mouseClick(dialog.text_button, LEFT)
    assert list(tmp_path.glob("*.txt")) == [] and dialog.status_label.text() == ""


def test_an_unwritable_destination_is_reported_not_raised(qtbot, window, band_work, tmp_path, monkeypatch):
    dialog = open_sheet(qtbot, window, band_work)
    choose_file(monkeypatch, tmp_path / "no-existe" / "sheet.txt")
    QTest.mouseClick(dialog.text_button, LEFT)
    assert dialog.last_error and dialog.status_label.text() == dialog.last_error


def test_an_unwritable_pdf_is_reported_instead_of_saved(qtbot, window, band_work, tmp_path, monkeypatch):
    dialog = open_sheet(qtbot, window, band_work)
    destination = tmp_path / "missing-folder" / "sheet.pdf"
    choose_file(monkeypatch, destination)
    QTest.mouseClick(dialog.pdf_button, LEFT)
    assert not destination.exists()
    assert dialog.last_error and "Saved" not in dialog.status_label.text()
    assert dialog.status_label.text() == dialog.last_error


def test_closing_the_work_closes_the_sheet(qtbot, window, band_work):
    dialog = open_sheet(qtbot, window, band_work)
    window.work_view.close_work()
    assert window.work_view.chord_sheet_dialog is None and not dialog.isVisible()
