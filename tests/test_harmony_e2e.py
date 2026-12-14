"""Audio chords and sections with real clicks: read chords button, source, style and simplified of the Notes view (with
their right click to go back to the default), sections row of the multitrack (click that loops the section, double
click that renames it, boundary that is dragged), suggested capo of the guitar viewer and the palette actions. The
chords engine does not run: its files are written by hand."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
from test_lyrics_sources_e2e import with_open_palette
from test_multitrack_e2e import band_work, multitrack, open_band_work, window  # noqa: F401

from zapada.app.mixer.multitrack_canvas import RULER_BARS_HEIGHT, RULER_CHORDS_HEIGHT
from zapada.app.tasks.task_session import TaskSession
from zapada.chords.document import ChordsDocument, ChordSegment, write_chords_file
from zapada.structure.document import Section, StructureDocument, read_structure_file, write_structure_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
# C major in 5 s blocks: C, Am, F, G (all open guitar shapes with capo 0).
PROGRESSION = [("C", 0, ""), ("Am", 9, "m"), ("F", 5, ""), ("G", 7, "")]


def write_harmony_files(root: Path, with_structure: bool = True, is_edited: bool = False) -> None:
    paths = WorkPaths(root)
    paths.analysis_dir.mkdir(parents=True, exist_ok=True)
    segments = [ChordSegment(index * 5.0, index * 5.0 + 5.0, symbol, pitch_class, None, suffix)
                for index, (symbol, pitch_class, suffix) in enumerate(PROGRESSION)]
    write_chords_file(paths.chords_file, ChordsDocument("C major", 440.0, segments))
    if with_structure:
        write_structure_file(paths.structure_file, StructureDocument(is_edited, [
            Section(0.0, 10.0, "verse", "A", 1), Section(10.0, 20.0, "chorus", "B", 0)]))


def view_file(root: Path):
    return read_view_file(WorkPaths(root).transcription_dir / VIEW_FILE_NAME)


def chord_texts(window) -> list[str]:
    return [span.symbol for span in multitrack(window).canvas.chords]


def sections_point(window, time: float) -> QPoint:
    canvas = multitrack(window).canvas
    return QPoint(round(canvas.x_of(time)), RULER_BARS_HEIGHT + RULER_CHORDS_HEIGHT + 6)


def test_the_chord_row_of_the_multitrack_follows_the_chosen_style(qtbot, window, band_work):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    assert chord_texts(window) == ["C", "Am", "F", "G"]
    controls = window.work_view.score_view.notes_view.chord_controls
    controls.choose_style("degrees")
    assert chord_texts(window) == ["I", "vi", "IV", "V"]
    controls.choose_style("both")
    assert chord_texts(window)[1] == "Am · vi"
    controls.choose_style("names")
    controls.toggle_simplified()
    assert view_file(band_work).is_chord_simplified
    controls.choose_source("notes")
    assert chord_texts(window) != ["C", "Am", "F", "G"]


def test_clicking_a_section_loops_it_and_double_clicking_renames_it(qtbot, window, band_work):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    canvas = multitrack(window).canvas
    multitrack(window).canvas.update()
    assert [section.label for section in canvas.sections] == ["verse", "chorus"]

    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, sections_point(window, 15.0))
    qtbot.waitUntil(lambda: canvas.loop is not None, timeout=3000)
    assert canvas.loop == pytest.approx((10.0, 20.0), abs=0.05)

    def answer_name() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QInputDialog)
        dialog.setTextValue("Bridge")
        dialog.accept()

    QTimer.singleShot(300, answer_name)
    QTest.mouseDClick(canvas, LEFT, NO_MODIFIER, sections_point(window, 15.0))
    qtbot.waitUntil(lambda: canvas.sections[1].label == "Bridge", timeout=5000)
    saved = read_structure_file(WorkPaths(band_work).structure_file)
    assert saved.is_edited and saved.sections[1].label == "Bridge"


def test_dragging_a_section_boundary_moves_it_and_marks_the_structure_as_edited(qtbot, window, band_work):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    canvas = multitrack(window).canvas
    canvas.update()
    start = sections_point(window, 10.0)
    end = sections_point(window, 12.0)
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, end)
    qtbot.waitUntil(lambda: read_structure_file(WorkPaths(band_work).structure_file).is_edited, timeout=5000)
    sections = read_structure_file(WorkPaths(band_work).structure_file).sections
    assert sections[0].end == pytest.approx(sections[1].start) and 11.0 < sections[0].end < 13.0
    assert canvas.sections[0].end == pytest.approx(sections[0].end)


def test_the_palette_offers_the_harmony_actions(qtbot, window, band_work):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    commands = {command.command_id: command for command in window.work_view.harmony_palette_commands()}
    assert {"harmony:chords", "harmony:structure", "harmony:source", "harmony:degrees", "harmony:names",
            "harmony:simplified"} <= set(commands)
    commands["harmony:degrees"].run()
    assert view_file(band_work).chord_style == "degrees"
    commands["harmony:simplified"].run()
    assert view_file(band_work).is_chord_simplified
    commands["harmony:source"].run()
    assert view_file(band_work).chord_source == "notes"


REPLACE_SECTIONS_QUESTION = (
    "You corrected the song sections by hand. Finding them again replaces them and the corrections are lost (a copy "
    "stays in the backups folder of the work). Continue?")


def ask_find_sections_from_the_palette(window, button: QMessageBox.StandardButton, questions: list[str]) -> None:
    """Asks for "Find the song sections" with a click in the palette and, if the replace question shows, clicks
    `button`."""
    def answer() -> None:
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            # The body and not the title: macOS message boxes have no title.
            questions.append(box.text())
            QTest.mouseClick(box.button(button), LEFT, NO_MODIFIER)

    def choose(palette) -> None:
        QTest.keyClicks(palette.input, "song sections")
        entries = [entry.label for entry in palette.model.entries]
        rect = palette.list_view.visualRect(palette.model.index(entries.index("Find the song sections")))
        QTimer.singleShot(300, answer)
        QTest.mouseClick(palette.list_view.viewport(), LEFT, NO_MODIFIER, rect.center())

    with_open_palette(window, choose)


@pytest.fixture
def enqueued_stages(window, monkeypatch):
    stages: list[str] = []

    def run_stage(_root, stage, score_file=None, extra_arguments=(), is_forced_cpu=False):
        stages.append(stage)
        return object()

    monkeypatch.setattr(window.work_view.runner, "run_stage", run_stage)
    monkeypatch.setattr(window.tasks, "_show_task_dialog", lambda _session: None)
    monkeypatch.setattr(TaskSession, "from_request", lambda *_arguments: object())
    return stages


def test_finding_the_sections_asks_before_replacing_corrected_ones_and_no_keeps_them(
        qtbot, window, band_work, enqueued_stages):
    write_harmony_files(band_work, is_edited=True)
    open_band_work(qtbot, window, band_work)
    questions: list[str] = []
    ask_find_sections_from_the_palette(window, QMessageBox.StandardButton.No, questions)
    assert questions == [REPLACE_SECTIONS_QUESTION]
    assert enqueued_stages == []


def test_finding_the_sections_replaces_the_corrected_ones_when_the_answer_is_yes(
        qtbot, window, band_work, enqueued_stages):
    write_harmony_files(band_work, is_edited=True)
    open_band_work(qtbot, window, band_work)
    questions: list[str] = []
    ask_find_sections_from_the_palette(window, QMessageBox.StandardButton.Yes, questions)
    assert questions == [REPLACE_SECTIONS_QUESTION]
    assert enqueued_stages == ["structure"]


def test_finding_the_sections_does_not_ask_when_they_were_never_corrected(qtbot, window, band_work, enqueued_stages):
    write_harmony_files(band_work)
    open_band_work(qtbot, window, band_work)
    questions: list[str] = []
    ask_find_sections_from_the_palette(window, QMessageBox.StandardButton.Yes, questions)
    assert questions == []
    assert enqueued_stages == ["structure"]
