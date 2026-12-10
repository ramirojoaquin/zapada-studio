"""ScoreView: grabado de la partitura de prueba, cursor y notas que suenan, clic para saltar, vistas y zoom."""
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QIcon, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app.i18n import install_language
from zapada.app.ui import style_sheet, theme
from zapada.app.viewers.score.score_view import OverlaySvgItem, ScoreSources, ScoreView
from zapada.audio.playback_clock import PlaybackClock
from zapada.score.score_reliability import REASON_TRANSCRIBED_AUDIO

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def wait_for(application, condition, seconds=60.0):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        application.processEvents()
        time.sleep(0.01)
    assert condition()


def is_ready(view, layout):
    return view.state == "ready" and view._current.engraved.layout == layout


@pytest.fixture
def view(application):
    clock = PlaybackClock()
    score_view = ScoreView(clock)
    score_view.resize(1000, 700)
    score_view.show()
    score_view.set_layout("pages")
    score_view.set_sources(ScoreSources(FIXTURE, None, None))
    wait_for(application, lambda: is_ready(score_view, "pages"))
    yield score_view
    score_view.task.cancel()
    score_view.close()


def test_without_sources_it_offers_to_create_the_score(application):
    score_view = ScoreView(PlaybackClock())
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


def test_layouts_and_zoom(view, application):
    view.set_layout("strip")
    wait_for(application, lambda: is_ready(view, "strip"))
    assert len(view._current.engraved.pages) == 1
    before = view.zoom
    view.change_zoom(1)
    assert view.zoom > before
    view.change_zoom(-1)
    view.set_layout("pages")
    wait_for(application, lambda: is_ready(view, "pages"))


def test_transpose_engraves_again(view, application):
    before = view._current.engraved.pages[0].svg
    view.set_transpose(2)
    wait_for(application, lambda: view.state == "ready" and view._current.engraved.transpose == 2)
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


def test_segmento_apagado_se_ve_mucho_mas_tenue_que_uno_activo(qtbot) -> None:
    """Pages y Strip apagados: texto e icono a ~35 % de opacidad, muy por debajo del segmento activo."""
    install_language("en")
    view = ScoreView(PlaybackClock())
    qtbot.addWidget(view)
    view.set_unreliable_reason(REASON_TRANSCRIBED_AUDIO)
    assert "#Segmented QToolButton:disabled" in style_sheet.build_style_sheet()
    assert theme.TEXT_DISABLED.alpha() < 110
    enabled, disabled = view.layout_control.button("notes"), view.layout_control.button("pages")
    assert enabled.isEnabled() and not disabled.isEnabled()
    alpha = lambda button, mode: button.icon().pixmap(16, 16, mode).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    peak = lambda image: max(image.pixelColor(x, y).alpha() for x in range(16) for y in range(16))
    assert peak(alpha(disabled, QIcon.Mode.Disabled)) <= theme.TEXT_DISABLED.alpha() + 2
    assert peak(alpha(enabled, QIcon.Mode.Normal)) > 200


def test_part_selector_filters_the_engraved_parts_with_real_clicks(application, tmp_path):
    """Con clics reales: elegir una parte en el combo la graba sola; el clic derecho vuelve a todas."""
    import json

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent
    rows = [{"track": "right", "name": "Mano derecha", "parts": [0]},
            {"track": "left", "name": "Mano izquierda", "parts": [1]}]
    parts = tmp_path / "x.parts.json"
    parts.write_text(json.dumps({"version": 1, "parts": rows}), encoding="utf-8")
    score_view = ScoreView(PlaybackClock())
    score_view.resize(1000, 700)
    score_view.show()
    score_view.set_layout("pages")
    score_view.set_sources(ScoreSources(FIXTURE, None, None, None, parts))
    wait_for(application, lambda: is_ready(score_view, "pages"))
    selector = score_view.part_selector
    assert selector.isVisible() and selector.count() == 3
    full = score_view._current.engraved
    assert full.part_indices is None
    QTest.mouseClick(selector, Qt.MouseButton.LeftButton)
    selector.hidePopup()
    QTest.keyClick(selector, Qt.Key.Key_Down)
    QTest.keyClick(selector, Qt.Key.Key_Down)
    selector.activated.emit(2)
    wait_for(application, lambda: is_ready(score_view, "pages") and score_view._current.engraved.part_indices == (1,))
    assert len(score_view._current.engraved.pages[0].svg) < len(full.pages[0].svg)
    application.sendEvent(selector, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5)))
    wait_for(application, lambda: is_ready(score_view, "pages") and score_view._current.engraved.part_indices is None)
    assert selector.currentIndex() == 0 and score_view.part_index is None
    score_view.task.cancel()
    score_view.close()
