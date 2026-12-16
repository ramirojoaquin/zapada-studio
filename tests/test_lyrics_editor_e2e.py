"""Lyrics editor with real clicks: choose a line, correct its text, drag the line, an edge and a word on the
time strip, join and split lines, ask to align one again, undo (button and Ctrl+Z), the palette and that the
corrections stay when the work opens again.

Nothing runs the engine: `runner.run_stage` is recorded. The player of the mix is a double."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.viewers.viewer_catalog import KARAOKE_VIEWER
from zapada.app.work.work_view import WorkView
from zapada.lyrics.document import LyricsHeader, build_lyrics_document, write_lyrics_document
from zapada.lyrics.editing import verse_text
from zapada.works.view_state import StageSlot
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
SECONDS = 30.0
VERSE_TEXTS = ["Hello world cruel today.", "Sing the voice of the sea.", "Everything begins again."]
VERSE_STARTS = [1.0, 8.0, 15.0]


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    window.work_view.shutdown()


class Enqueued:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def run_stage(self, _root, stage, score_file=None, extra_arguments=(), is_forced_cpu=False):
        self.calls.append((stage, tuple(extra_arguments)))
        return object()


def make_work(root: Path) -> WorkPaths:
    """Work with only the lead vocals separated (one track: it opens on the stage, not in the multitrack) and Whisper
    lyrics of 3 lines of 5 words, separated by long pauses."""
    paths = make_mix_work(root, seconds=SECONDS, tones={"lead_vocals": 220.0})
    write_tone(paths.audio_file, 220.0, SECONDS)
    words = []
    for text, start in zip(VERSE_TEXTS, VERSE_STARTS, strict=True):
        for index, word in enumerate(text.split()):
            words.append({"text": word, "start": start + index * 0.6, "end": start + index * 0.6 + 0.5, "score": 0.9,
                          "chars": []})
    header = LyricsHeader("es", "detected", 0.9, "large-v3", "int8_float16", SECONDS)
    write_lyrics_document(paths.lyrics_file, build_lyrics_document(
        words, header, "jonatasgrosman/wav2vec2-large-xlsr-53-spanish"))
    return paths


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, NO_MODIFIER, position or widget.rect().center())


def open_editor(qtbot, window, paths: WorkPaths, monkeypatch):
    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    view = window.work_view
    view.sidebar.show_page("work")
    enqueued = Enqueued()
    monkeypatch.setattr(view.runner, "run_stage", enqueued.run_stage)
    view.task_requested.disconnect(window.tasks.start_task)
    view.task_requested.connect(lambda request: request.enqueue())
    click(view.actions_panel.lyrics_source.edit_button)
    editor = view.lyrics_editor
    assert editor is not None and editor.isVisible()
    return view, editor, enqueued


def drag(widget: QWidget, start: QPointF, delta_x: float) -> None:
    """Grabs at `start`, moves `delta_x` pixels with the button pressed and releases."""
    origin = start.toPoint()
    QTest.mousePress(widget, LEFT, NO_MODIFIER, origin)
    for step in range(1, 5):
        QTest.mouseMove(widget, origin + QPoint(round(delta_x * step / 4), 0))
    QTest.mouseRelease(widget, LEFT, NO_MODIFIER, origin + QPoint(round(delta_x), 0))


def stored_verses(paths: WorkPaths) -> list[dict]:
    return json.loads(paths.lyrics_file.read_text(encoding="utf-8"))["verses"]


def stored_texts(paths: WorkPaths) -> list[str]:
    return [verse_text(verse) for verse in stored_verses(paths)]


def select_row(editor, row: int) -> None:
    rect = editor.verse_list.visualItemRect(editor.verse_list.item(row))
    QTest.mouseClick(editor.verse_list.viewport(), LEFT, NO_MODIFIER, rect.center())
    assert editor.verse_list.currentRow() == row


def type_text(editor, text: str) -> None:
    editor.text_edit.selectAll()
    QTest.keyClicks(editor.text_edit, text)
    QTest.keyClick(editor.text_edit, Qt.Key.Key_Return)


def test_the_editor_shows_the_lines_and_opens_with_the_first(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    assert editor.verse_list.count() == 3 and editor.verse_list.currentRow() == 0
    assert editor.text_edit.text() == VERSE_TEXTS[0]
    assert not editor.undo_button.isEnabled() and editor.merge_button.isEnabled()
    select_row(editor, 2)
    assert editor.text_edit.text().startswith("Everything") and not editor.merge_button.isEnabled()


def test_correcting_the_text_saves_it_marks_the_lyrics_corrected_and_undoes(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 1)
    before = stored_texts(paths)[1]
    type_text(editor, "Sing the voice of the sky")
    assert stored_texts(paths)[1] == "Sing the voice of the sky"
    assert json.loads(paths.lyrics_file.read_text(encoding="utf-8"))["is_edited"] is True
    assert "Corrected by hand" in view.actions_panel.lyrics_source.status.text()
    click(editor.undo_button)
    assert stored_texts(paths)[1] == before and not editor.undo_button.isEnabled()


def test_dragging_the_line_an_edge_and_a_word_moves_the_times(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 1)
    timeline = editor.timeline
    start, end = editor.session.verse_span(1)

    # The whole line: grabbed by its row and moved right.
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 60)
    moved_start, moved_end = editor.session.verse_span(1)
    assert moved_start > start + 0.3 and moved_end - moved_start == pytest.approx(end - start, abs=0.01)
    assert stored_verses(paths)[1]["start"] == pytest.approx(moved_start)

    # The right edge: grabbed by its end and the line shrinks.
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.right() - 1, rect.center().y()), -40)
    resized_start, resized_end = editor.session.verse_span(1)
    assert resized_start == pytest.approx(moved_start, abs=0.01) and resized_end < moved_end - 0.2

    # A word: grabbed on its row.
    word_before = editor.session.verses[1]["words"][2]["start"]
    rect = timeline.word_rect(2)
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 25)
    assert editor.session.verses[1]["words"][2]["start"] > word_before + 0.1
    assert stored_verses(paths)[1]["words"][2]["start"] == pytest.approx(
        editor.session.verses[1]["words"][2]["start"])


def test_undo_with_the_button_and_ctrl_z_reverts_each_drag(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    timeline = editor.timeline
    original = editor.session.verse_span(0)
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 50)
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 50)
    twice = editor.session.verse_span(0)
    assert twice[0] > original[0]
    click(editor.undo_button)
    once = editor.session.verse_span(0)
    assert original[0] < once[0] < twice[0]
    editor.activateWindow()
    QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert editor.session.verse_span(0) == pytest.approx(original)
    assert stored_verses(paths)[0]["start"] == pytest.approx(original[0])


def test_joining_and_splitting_lines(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    click(editor.merge_button)
    assert len(stored_verses(paths)) == 2
    assert stored_texts(paths)[0] == f"{VERSE_TEXTS[0]} {VERSE_TEXTS[1]}"
    assert editor.verse_list.count() == 2

    editor.text_edit.setCursorPosition(len("Hello world "))
    click(editor.split_button)
    assert stored_texts(paths)[:2] == ["Hello world", "cruel today. Sing the voice of the sea."]
    click(editor.undo_button)
    click(editor.undo_button)
    assert stored_texts(paths) == VERSE_TEXTS


def test_realigning_a_line_queues_the_engine_with_its_index(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 2)
    click(editor.realign_button)
    assert enqueued.calls == [("lyrics", ("--realign-verse", "2"))]


def test_changing_the_text_marks_the_line_to_align(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    type_text(editor, "A totally different phrase as always")
    assert stored_verses(paths)[0]["needs_realign"] is True
    assert editor.verse_list.item(0).text().endswith("*")
    assert "realign" in editor.status.text()


def test_corrections_stay_after_closing_the_editor_and_reopening_the_work(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 2)
    type_text(editor, "Everything is born again")
    click(editor.close_button)
    qtbot.waitUntil(lambda: view.lyrics_editor is None)

    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    reopened = window.work_view
    reopened.sidebar.show_page("work")
    assert "Corrected by hand" in reopened.actions_panel.lyrics_source.status.text()
    click(reopened.actions_panel.lyrics_source.edit_button)
    assert reopened.lyrics_editor.verse_list.count() == 3
    select_row(reopened.lyrics_editor, 2)
    assert reopened.lyrics_editor.text_edit.text() == "Everything is born again"
    assert [verse_text(verse) for verse in reopened.lyrics_editor.session.verses][:2] == VERSE_TEXTS[:2]


def test_the_palette_offers_undo_and_align_with_the_editor_open(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    view, editor, enqueued = open_editor(qtbot, window, paths, monkeypatch)
    commands = {command.command_id: command for command in view.lyrics_palette_commands()}
    assert {"lyrics:search", "lyrics:paste", "lyrics:file", "lyrics:whisper", "lyrics:edit", "lyrics:undo",
            "lyrics:realign"} == set(commands)
    commands["lyrics:realign"].run()
    assert enqueued.calls == [("lyrics", ("--realign-verse", "0"))]
    rect = editor.timeline.verse_rect()
    drag(editor.timeline, QPointF(rect.center().x(), rect.center().y()), 50)
    assert editor.undo_button.isEnabled()
    commands["lyrics:undo"].run()
    assert not editor.undo_button.isEnabled()
    click(editor.close_button)
    qtbot.waitUntil(lambda: view.lyrics_editor is None)
    assert "lyrics:undo" not in {command.command_id for command in view.lyrics_palette_commands()}


def test_the_editor_closes_with_its_work(qtbot, window, tmp_path, monkeypatch):
    first = make_work(tmp_path / "first")
    second = make_work(tmp_path / "second")
    view, editor, enqueued = open_editor(qtbot, window, first, monkeypatch)
    window.open_work(second.root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    assert view.lyrics_editor is None
    assert not editor.isVisible()
    assert enqueued.calls == []

    view.sidebar.show_page("work")
    click(view.actions_panel.lyrics_source.edit_button)
    assert view.lyrics_editor is not None
    window.show_library()
    assert view.lyrics_editor is None


def double_click(widget: QWidget, position: QPoint) -> None:
    """The events of a real double click: press, release, the second press as a double click, release."""
    point = QPointF(position)
    for kind, button, buttons in ((QEvent.Type.MouseButtonPress, LEFT, LEFT),
                                  (QEvent.Type.MouseButtonRelease, LEFT, Qt.MouseButton.NoButton),
                                  (QEvent.Type.MouseButtonDblClick, LEFT, LEFT),
                                  (QEvent.Type.MouseButtonRelease, LEFT, Qt.MouseButton.NoButton)):
        QApplication.sendEvent(widget, QMouseEvent(kind, point, widget.mapToGlobal(point), button, buttons,
                                                   NO_MODIFIER))


def inline_editor(editor, row: int):
    """Double-clicks the row and returns the line edit that opens inside it."""
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    rect = editor.verse_list.visualItemRect(editor.verse_list.item(row))
    double_click(editor.verse_list.viewport(), rect.center())
    inline = editor.verse_list.findChild(QLineEdit, "LyricsEditorInline")
    assert inline is not None and inline.isVisible()
    return inline


def test_double_click_edits_the_line_in_its_row_enter_saves_and_escape_cancels(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    inline = inline_editor(editor, 1)
    assert inline.text() == VERSE_TEXTS[1]
    inline.selectAll()
    QTest.keyClicks(inline, "Sing the voice of the wind")
    QTest.keyClick(inline, Qt.Key.Key_Escape)
    assert stored_texts(paths)[1] == VERSE_TEXTS[1] and editor.isVisible()
    inline = inline_editor(editor, 1)
    inline.selectAll()
    QTest.keyClicks(inline, "Sing the voice of the wind")
    QTest.keyClick(inline, Qt.Key.Key_Return)
    assert stored_texts(paths)[1] == "Sing the voice of the wind"
    verse = stored_verses(paths)[1]
    assert (verse["start"], verse["needs_realign"]) == (8.0, True) and verse["end"] == pytest.approx(11.5)
    assert editor.verse_list.currentRow() == 1 and "*" in editor.verse_list.item(1).text()


def test_the_edit_button_opens_the_same_inline_editor(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 2)
    click(editor.edit_button)
    inline = editor.verse_list.findChild(QLineEdit, "LyricsEditorInline")
    assert inline is not None and inline.text() == VERSE_TEXTS[2]
    QTest.keyClick(inline, Qt.Key.Key_Escape)


def test_escape_in_the_text_line_cancels_and_restore_brings_back_the_transcribed_text(
        qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    assert not editor.restore_button.isEnabled()
    editor.text_edit.setFocus()
    editor.text_edit.selectAll()
    QTest.keyClicks(editor.text_edit, "Something else")
    QTest.keyClick(editor.text_edit, Qt.Key.Key_Escape)
    assert editor.text_edit.text() == VERSE_TEXTS[0] and editor.isVisible()
    type_text(editor, "Hello word cruel today.")
    assert stored_texts(paths)[0] == "Hello word cruel today." and editor.restore_button.isEnabled()
    click(editor.restore_button)
    assert stored_texts(paths)[0] == VERSE_TEXTS[0]
    verse = stored_verses(paths)[0]
    assert "needs_realign" not in verse and "transcribed" not in verse and not editor.restore_button.isEnabled()
    assert verse["words"][0]["start"] == pytest.approx(VERSE_STARTS[0])


def test_the_inline_editor_leaves_the_time_of_the_row_visible(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "work")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    inline = inline_editor(editor, 1)
    row = editor.verse_list.visualItemRect(editor.verse_list.item(1))
    time_width = editor.verse_list.fontMetrics().horizontalAdvance(editor.verse_list.item(1).text().split("   ")[0])
    assert inline.geometry().left() >= row.left() + time_width
    QTest.keyClick(inline, Qt.Key.Key_Escape)


@pytest.fixture
def karaoke(qtbot, window, tmp_path, monkeypatch):
    """The karaoke of the stage, 3 lines, shown, with the song at the second line."""
    paths = make_work(tmp_path / "work")
    view, _editor, enqueued = open_editor(qtbot, window, paths, monkeypatch)
    view.lyrics_editor.close()
    karaoke = view.stage.karaoke
    view.stage.set_slots((StageSlot(KARAOKE_VIEWER),))
    view.song_viewers.load_lyrics(paths)
    qtbot.waitUntil(karaoke.isVisible)
    karaoke.clock.jump(VERSE_STARTS[1] + 1.0)
    karaoke.paths, karaoke.view, karaoke.enqueued = paths, view, enqueued
    return karaoke


def line_center(karaoke, index: int) -> QPoint:
    rect = karaoke.visible_line_rects()[index][1]
    return rect.center().toPoint()


def test_double_clicking_a_line_of_the_karaoke_edits_it_in_place_enter_saves_and_escape_cancels(karaoke):
    overlay = karaoke.line_editor
    double_click(karaoke, line_center(karaoke, 1))
    assert overlay.is_editing() and overlay.editor.text() == VERSE_TEXTS[1]
    overlay.editor.selectAll()
    QTest.keyClicks(overlay.editor, "Sing the voice of the wind")
    QTest.keyClick(overlay.editor, Qt.Key.Key_Escape)
    assert not overlay.is_editing() and stored_texts(karaoke.paths)[1] == VERSE_TEXTS[1]
    double_click(karaoke, line_center(karaoke, 1))
    overlay.editor.selectAll()
    QTest.keyClicks(overlay.editor, "Sing the voice of the wind")
    QTest.keyClick(overlay.editor, Qt.Key.Key_Return)
    assert not overlay.is_editing()
    assert stored_texts(karaoke.paths)[1] == "Sing the voice of the wind"
    assert stored_verses(karaoke.paths)[1]["needs_realign"] is True
    assert [line.text for line in karaoke.lines][1] == "Sing the voice of the wind"


def test_the_pencil_of_the_karaoke_shows_on_hover_and_edits_the_current_line(karaoke):
    overlay = karaoke.line_editor
    assert not overlay.pencil.isVisible()
    QTest.mouseMove(karaoke, line_center(karaoke, 1))
    QApplication.sendEvent(karaoke, QEvent(QEvent.Type.Enter))
    assert overlay.pencil.isVisible()
    click(overlay.pencil)
    assert overlay.is_editing() and overlay.editor.text() == VERSE_TEXTS[1]
    overlay.editor.selectAll()
    QTest.keyClicks(overlay.editor, "Sing the voice of the deep sea")
    QTest.keyClick(overlay.editor, Qt.Key.Key_Return)
    assert stored_texts(karaoke.paths)[1] == "Sing the voice of the deep sea"


def test_an_unchanged_line_is_not_saved_and_the_edit_tells_the_work_view(karaoke):
    overlay = karaoke.line_editor
    changes = []
    karaoke.view.song_viewers.lyrics_line_edited.connect(lambda: changes.append(True))
    before = karaoke.paths.lyrics_file.read_text(encoding="utf-8")
    double_click(karaoke, line_center(karaoke, 1))
    QTest.keyClick(overlay.editor, Qt.Key.Key_Return)
    assert karaoke.paths.lyrics_file.read_text(encoding="utf-8") == before and not changes
    double_click(karaoke, line_center(karaoke, 1))
    overlay.editor.selectAll()
    QTest.keyClicks(overlay.editor, "Sing the voice of the wind")
    QTest.keyClick(overlay.editor, Qt.Key.Key_Return)
    assert changes == [True]


def test_two_quick_corrections_on_the_karaoke_queue_one_realign_job_for_both_verses(qtbot, karaoke):
    # A quiet period longer than the slowest runner takes for both corrections, so the order is the same everywhere.
    karaoke.view.lyrics_realign._timer.setInterval(3000)
    overlay = karaoke.line_editor
    for index, text in ((1, "Sing the voice of the wind"), (2, "Everything begins anew")):
        karaoke.clock.jump(VERSE_STARTS[index] + 1.0)
        QApplication.processEvents()
        lines = karaoke.visible_line_rects()
        current = min(range(len(lines)), key=lambda n: abs(lines[n][1].center().y() - karaoke.height() / 2))
        double_click(karaoke, line_center(karaoke, current))
        overlay.editor.selectAll()
        QTest.keyClicks(overlay.editor, text)
        QTest.keyClick(overlay.editor, Qt.Key.Key_Return)
    assert karaoke.enqueued.calls == []
    qtbot.waitUntil(lambda: bool(karaoke.enqueued.calls), timeout=8000)
    assert [arguments for stage, arguments in karaoke.enqueued.calls if stage == "lyrics"] == [
        ("--realign-verse", "1", "--realign-verse", "2")]
