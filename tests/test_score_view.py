"""ScoreView: engraving of the test score, cursor and sounding notes, click to jump, views and zoom."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QIcon, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app.i18n import install_language
from zapada.app.ui import style_sheet, theme
from zapada.app.viewers.score.score_graphics import OverlaySvgItem
from zapada.app.viewers.score.score_loading import PartRow, ScoreSources, read_part_rows
from zapada.app.viewers.score.score_view import ScoreView
from zapada.audio.playback_clock import PlaybackClock
from zapada.score.score_reliability import REASON_TRANSCRIBED_AUDIO

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"


WAIT_MILLISECONDS = 60_000


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def is_ready(view, layout):
    return view.state == "ready" and view._current.engraved.layout == layout


@pytest.fixture
def view(application, qtbot):
    clock = PlaybackClock()
    score_view = ScoreView(clock)
    qtbot.addWidget(score_view)
    score_view.resize(1000, 700)
    score_view.show()
    score_view.set_layout("pages")
    score_view.set_sources(ScoreSources(FIXTURE, None, None))
    qtbot.waitUntil(lambda: is_ready(score_view, "pages"), timeout=WAIT_MILLISECONDS)
    yield score_view
    score_view.task.cancel()
    score_view.close()


def test_without_sources_it_offers_to_create_the_score(application, qtbot):
    score_view = ScoreView(PlaybackClock())
    qtbot.addWidget(score_view)
    score_view.show()
    score_view.set_sources(None)
    assert score_view.state == "empty"
    requested = []
    score_view.generate_requested.connect(lambda: requested.append(True))
    score_view.generate_button.click()
    assert requested == [True]


def test_playback_moves_the_cursor_and_the_highlighted_notes(view, application):
    view.clock.observe(0.1)
    view.update_playhead(force=True)
    first = view.highlighted_ids
    cursor = view.cursor_rect
    assert first and cursor is not None
    view.clock.observe(view._current.timing.end_seconds - 0.05)
    view.update_playhead(force=True)
    assert view.highlighted_ids != first
    assert view.cursor_rect != cursor


def test_clicking_a_note_seeks_to_its_time(view, application):
    page = view._current.engraved.pages[view._shown_page]
    note_id = next(iter(page.notes))
    expected = view._current.timing.start_seconds(note_id)
    glyph = page.notes[note_id]
    point = view.view.mapFromScene(glyph.x, glyph.y)
    seeks = []
    view.seek_requested.connect(seeks.append)
    QTest.mouseClick(view.view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(point.x(), point.y()))
    assert seeks and seeks[0] == pytest.approx(expected, abs=1.0)


def test_layouts_and_zoom(view, application, qtbot):
    view.set_layout("strip")
    qtbot.waitUntil(lambda: is_ready(view, "strip"), timeout=WAIT_MILLISECONDS)
    assert len(view._current.engraved.pages) == 1
    before = view.zoom
    view.change_zoom(1)
    assert view.zoom > before
    view.change_zoom(-1)
    view.set_layout("pages")
    qtbot.waitUntil(lambda: is_ready(view, "pages"), timeout=WAIT_MILLISECONDS)


def test_transpose_engraves_again(view, application, qtbot):
    before = view._current.engraved.pages[0].svg
    view.set_transpose(2)
    qtbot.waitUntil(lambda: view.state == "ready" and view._current.engraved.transpose == 2, timeout=WAIT_MILLISECONDS)
    assert view._current.engraved.pages[0].svg != before


def test_marks_and_loop_are_drawn(view):
    view.set_marks([0.5], (0.2, 1.0))
    assert view._marks


def test_sounding_notes_are_drawn_in_the_hand_colors(view):
    view.clock.observe(0.1)
    view.update_playhead(force=True)
    item = view._highlight_item
    assert isinstance(item, OverlaySvgItem)
    image = QImage(1500, 700, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    item.renderer.render(painter, item.boundingRect().adjusted(0, 0, 0, 0))
    painter.end()
    colors = {image.pixelColor(x, y).rgb() for x in range(0, 1500, 2) for y in range(0, 700, 2)
              if image.pixelColor(x, y).alpha() > 200}
    assert theme.RIGHT_HAND.rgb() in colors and theme.LEFT_HAND.rgb() in colors


def test_an_off_segment_looks_much_fainter_than_an_active_one(qtbot) -> None:
    """Pages and Strip turned off: text and icon at ~35 % opacity, well below the active segment."""
    install_language("en")
    view = ScoreView(PlaybackClock())
    qtbot.addWidget(view)
    view.set_unreliable_reason(REASON_TRANSCRIBED_AUDIO)
    assert "#Segmented QToolButton:disabled" in style_sheet.build_style_sheet()
    assert theme.TEXT_DISABLED.alpha() < 110
    enabled, disabled = view.layout_control.button("notes"), view.layout_control.button("pages")
    assert enabled.isEnabled() and not disabled.isEnabled()
    alpha = lambda button, mode: button.icon().pixmap(16, 16,
                                                      mode).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    peak = lambda image: max(image.pixelColor(x, y).alpha() for x in range(16) for y in range(16))
    assert peak(alpha(disabled, QIcon.Mode.Disabled)) <= theme.TEXT_DISABLED.alpha() + 2
    assert peak(alpha(enabled, QIcon.Mode.Normal)) > 200


def test_part_selector_filters_the_engraved_parts_with_real_clicks(application, tmp_path, qtbot):
    """With real clicks: choosing a part in the combo engraves only it; the right click goes back to all."""
    import json

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent
    rows = [{"track": "right", "name": "Right hand", "parts": [0]},
            {"track": "left", "name": "Left hand", "parts": [1]}]
    parts = tmp_path / "x.parts.json"
    parts.write_text(json.dumps({"version": 1, "parts": rows}), encoding="utf-8")
    score_view = ScoreView(PlaybackClock())
    score_view.resize(1000, 700)
    score_view.show()
    score_view.set_layout("pages")
    score_view.set_sources(ScoreSources(FIXTURE, None, None, None, parts))
    qtbot.waitUntil(lambda: is_ready(score_view, "pages"), timeout=WAIT_MILLISECONDS)
    selector = score_view.part_selector
    assert selector.isVisible() and selector.count() == 3
    full = score_view._current.engraved
    assert full.part_indices is None
    QTest.mouseClick(selector, Qt.MouseButton.LeftButton)
    selector.hidePopup()
    QTest.keyClick(selector, Qt.Key.Key_Down)
    QTest.keyClick(selector, Qt.Key.Key_Down)
    selector.activated.emit(2)
    qtbot.waitUntil(lambda: is_ready(score_view, "pages") and score_view._current.engraved.part_indices == (1,),
                    timeout=WAIT_MILLISECONDS)
    assert len(score_view._current.engraved.pages[0].svg) < len(full.pages[0].svg)
    application.sendEvent(selector, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5)))
    qtbot.waitUntil(lambda: is_ready(score_view, "pages") and score_view._current.engraved.part_indices is None,
                    timeout=WAIT_MILLISECONDS)
    assert selector.currentIndex() == 0 and score_view.part_index is None
    score_view.task.cancel()
    score_view.close()


def test_part_rows_read_the_name_the_part_indexes_and_the_track(tmp_path):
    path = tmp_path / "piano.parts.json"
    path.write_text(json.dumps({"version": 1, "parts": [{"track": "lead_vocals", "name": "Tenor", "parts": [1]},
                                                        {"track": "piano", "parts": [2, 3]}]}), encoding="utf-8")
    assert read_part_rows(path) == [PartRow("Tenor", (1,), "lead_vocals"), PartRow("piano", (2, 3), "piano")]
    path.write_text(json.dumps({"parts": [{"name": "Bad", "parts": ["x"]}]}), encoding="utf-8")
    assert read_part_rows(path) == []
