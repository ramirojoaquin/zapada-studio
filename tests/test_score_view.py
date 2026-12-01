"""ScoreView: grabado de la partitura de prueba, cursor y notas que suenan, clic para saltar, vistas y zoom."""
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from piano_lab.app.clock import PlaybackClock
from PySide6.QtGui import QIcon, QImage, QPainter

from piano_lab.app import theme
from piano_lab.app.i18n import install_language
from piano_lab.score_reliability import REASON_TRANSCRIBED_AUDIO
from piano_lab.app.score_view import OverlaySvgItem, ScoreSources, ScoreView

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
    assert "#Segmented QToolButton:disabled" in theme.build_style_sheet()
    assert theme.TEXT_DISABLED.alpha() < 110
    enabled, disabled = view.layout_control.button("notes"), view.layout_control.button("pages")
    assert enabled.isEnabled() and not disabled.isEnabled()
    alpha = lambda button, mode: button.icon().pixmap(16, 16, mode).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    peak = lambda image: max(image.pixelColor(x, y).alpha() for x in range(16) for y in range(16))
    assert peak(alpha(disabled, QIcon.Mode.Disabled)) <= theme.TEXT_DISABLED.alpha() + 2
    assert peak(alpha(enabled, QIcon.Mode.Normal)) > 200
