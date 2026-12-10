"""Sincronía de la partitura (COMP-15) con clics reales: tocar compases mientras suena, arrastrar un ancla, quitarla con
el botón derecho, deshacer y rehacer, y que el cursor siga la grabación tras sincronizar."""
import json
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_notes_view_e2e import make_kind_work
from test_staff_pane import click_header, english, open_work, process_pool, window  # noqa: F401

from zapada.app.viewers.score.score_view import ScoreSources, ScoreView
from zapada.app.work.undo_order import UndoOrder
from zapada.audio.playback_clock import PlaybackClock
from zapada.score.score_sync import ORIGIN_AUTO, ORIGIN_MANUAL, drag_seconds, read_sync_file

FIXTURE = Path(__file__).parent / "fixtures" / "tempo-changes.musicxml"
MEASURE_STARTS = [0.0, 3.0, 7.0, 9.0]  # el tempo real de la grabación, que el de 120 por minuto no sigue


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def wait_for(application, condition, seconds=60.0):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        application.processEvents()
        time.sleep(0.01)
    assert condition()


def open_view(application, sources: ScoreSources) -> ScoreView:
    view = ScoreView(PlaybackClock())
    view.resize(1000, 700)
    view.show()
    view.set_layout("pages")
    view.set_sources(sources)
    wait_for(application, lambda: view.state == "ready" and view._current.engraved.layout == "pages")
    return view


@pytest.fixture
def view(application, tmp_path):
    score_view = open_view(application, ScoreSources(FIXTURE, sync=tmp_path / "score" / "omr.sync.json"))
    yield score_view
    score_view.task.cancel()
    score_view.close()


def measure_rect(view: ScoreView, index: int):
    measure_id = view._current.timing.measures[index][0]
    return view._geometry[view._shown_page].measure_rects[measure_id]


def viewport_point(view: ScoreView, scene_point: QPointF) -> QPoint:
    return view.view.mapFromScene(scene_point)


def click_measure(view: ScoreView, index: int, button=Qt.MouseButton.LeftButton) -> None:
    rect = measure_rect(view, index)
    QTest.mouseClick(view.view.viewport(), button, pos=viewport_point(view, QPointF(rect.center().x(), rect.top() + 2)))


def handle_of(view: ScoreView, index: int):
    return next(handle for handle in view.anchor_handles if handle.measure == index)


def handle_point(view: ScoreView, index: int) -> QPoint:
    return viewport_point(view, handle_of(view, index).sceneBoundingRect().center())


def tap_all_measures(view: ScoreView) -> None:
    """Toca cada compás cuando "suena": el reloj salta al instante en que empieza y se hace el clic."""
    view.clock.set_playing(True)
    for index, seconds in enumerate(MEASURE_STARTS):
        view.clock.jump(seconds)
        click_measure(view, index)
    view.clock.set_playing(False)


def cursor_measure(view: ScoreView, seconds: float) -> int | None:
    """En qué compás está el cursor de la partitura cuando el audio va por `seconds`."""
    view.clock.jump(seconds)
    view.update_playhead(force=True)
    x = view.cursor_rect.center().x()
    return next((index for index in range(len(MEASURE_STARTS))
                 if measure_rect(view, index).left() - 1 <= x <= measure_rect(view, index).right() + 1), None)


def test_tapping_the_measures_while_it_plays_syncs_the_cursor_with_the_recording(view):
    assert cursor_measure(view, 5.0) == 2  # a 120 por minuto, a los 5 s van por el compás 3
    view.set_syncing(True)
    tap_all_measures(view)
    assert [anchor.measure for anchor in view.sync_anchors] == [0, 1, 2, 3]
    assert [anchor.seconds for anchor in view.sync_anchors] == pytest.approx(MEASURE_STARTS, abs=0.3)
    assert {anchor.origin for anchor in view.sync_anchors} == {ORIGIN_MANUAL}
    assert [seconds for _id, seconds in view._current.timing.measures] == pytest.approx(MEASURE_STARTS, abs=0.3)
    assert cursor_measure(view, 5.0) == 1  # con las anclas, a los 5 s todavía van por el compás 2
    assert cursor_measure(view, 8.0) == 2
    assert cursor_measure(view, 9.5) == 3


def test_a_click_while_syncing_marks_the_measure_and_does_not_seek(view):
    seeks = []
    view.seek_requested.connect(seeks.append)
    view.set_syncing(True)
    view.clock.jump(2.0)
    click_measure(view, 1)
    assert seeks == [] and view.sync_anchors[0].measure == 1
    view.set_syncing(False)
    click_measure(view, 2)
    assert len(seeks) == 1 and len(view.sync_anchors) == 1


def test_dragging_an_anchor_moves_where_its_measure_starts(view):
    view.set_syncing(True)
    tap_all_measures(view)
    before = view.sync_anchors[2].seconds
    start = handle_point(view, 2)
    end = QPoint(start.x() + 30, start.y())
    QTest.mousePress(view.view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view.view.viewport(), end)
    QTest.mouseRelease(view.view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    after = view.sync_anchors[2]
    delta = 30 / view.view.transform().m11()
    duration = MEASURE_STARTS[3] - MEASURE_STARTS[2]
    lower, upper = view._table.neighbor_limits(2)
    assert after.seconds == pytest.approx(
        drag_seconds(before, delta, measure_rect(view, 2).width(), duration, lower, upper), abs=0.3)
    assert after.seconds > before + 0.01 and after.origin == ORIGIN_MANUAL
    assert view.anchor_handles and handle_of(view, 2).x() == 0.0


def test_a_drag_never_crosses_the_next_anchor(view):
    view.set_syncing(True)
    tap_all_measures(view)
    start = handle_point(view, 1)
    end = QPoint(start.x() + 4000, start.y())
    QTest.mousePress(view.view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view.view.viewport(), end)
    QTest.mouseRelease(view.view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert view.sync_anchors[1].seconds < view.sync_anchors[2].seconds


def test_right_clicking_an_anchor_removes_it_and_undo_brings_it_back(view):
    view.set_syncing(True)
    tap_all_measures(view)
    QTest.mouseClick(view.view.viewport(), Qt.MouseButton.RightButton, pos=handle_point(view, 1))
    assert [anchor.measure for anchor in view.sync_anchors] == [0, 2, 3]
    assert all(handle.measure != 1 for handle in view.anchor_handles)
    assert view.undo()
    assert [anchor.measure for anchor in view.sync_anchors] == [0, 1, 2, 3]
    assert any(handle.measure == 1 for handle in view.anchor_handles)


def test_undo_and_redo_follow_each_edit_and_share_the_order_of_the_session(view):
    order = UndoOrder({"sync": view})
    view.sync_edited.connect(lambda: order.note_edit("sync"))
    view.set_syncing(True)
    tap_all_measures(view)
    start = handle_point(view, 2)
    end = QPoint(start.x() + 30, start.y())
    moved = view.sync_anchors[2].seconds
    QTest.mousePress(view.view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view.view.viewport(), end)
    QTest.mouseRelease(view.view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    dragged = view.sync_anchors[2].seconds
    assert dragged != moved
    assert order.undo() == "sync" and view.sync_anchors[2].seconds == pytest.approx(moved)
    assert cursor_measure(view, 5.0) == 1
    assert order.redo() == "sync" and view.sync_anchors[2].seconds == pytest.approx(dragged)
    for _ in range(5):
        assert order.undo() == "sync"
    assert view.sync_anchors == ()
    assert order.undo() is None
    assert cursor_measure(view, 5.0) == 2  # sin anclas vuelve el tempo de siempre


def test_the_anchors_are_saved_and_come_back_when_the_score_is_opened_again(application, tmp_path):
    sync_path = tmp_path / "score" / "omr.sync.json"
    first = open_view(application, ScoreSources(FIXTURE, sync=sync_path))
    first.set_syncing(True)
    tap_all_measures(first)
    first.task.cancel()
    first.close()
    assert read_sync_file(sync_path).measure_count == 4
    second = open_view(application, ScoreSources(FIXTURE, sync=sync_path))
    assert [anchor.measure for anchor in second.sync_anchors] == [0, 1, 2, 3]
    assert [seconds for _id, seconds in second._current.timing.measures] == pytest.approx(MEASURE_STARTS, abs=0.3)
    assert cursor_measure(second, 5.0) == 1
    second.set_syncing(True)
    assert len(second.sync_anchors) == 4 and all(anchor.origin == ORIGIN_MANUAL for anchor in second.sync_anchors)
    second.task.cancel()
    second.close()


def test_a_score_with_a_tempo_map_arms_its_anchors_from_the_detected_beats(application, tmp_path):
    beats = [0.0, 0.8, 1.7, 2.7, 3.8, 4.8, 5.7, 6.5, 7.2, 7.8, 8.4, 9.0, 9.7, 10.5, 11.4, 12.4, 13.5]
    tempo = tmp_path / "score" / "omr.tempo.json"
    tempo.parent.mkdir()
    tempo.write_text(json.dumps({"beats": beats, "measures": [{"number": index + 1, "time": beats[4 * index],
                                                               "start_beat": 4 * index, "beats": 4}
                                                              for index in range(4)]}))
    view = open_view(application, ScoreSources(FIXTURE, tempo, sync=tmp_path / "score" / "omr.sync.json"))
    messages = []
    view.sync_message.connect(messages.append)
    view.set_syncing(True)
    assert [anchor.seconds for anchor in view.sync_anchors] == pytest.approx([beats[0], beats[4], beats[8], beats[12]])
    assert {anchor.origin for anchor in view.sync_anchors} == {ORIGIN_AUTO}
    assert len(view.anchor_handles) == 4
    assert view.undo() and view.sync_anchors == ()
    view.task.cancel()
    view.close()


def test_arming_without_detected_beats_says_so_and_changes_nothing(view):
    messages = []
    view.sync_message.connect(messages.append)
    view.set_syncing(True)
    assert view.sync_anchors == () and len(messages) == 2
    assert not view.arm_sync()


def test_the_palette_commands_tap_the_next_measure_and_toggle_the_mode(view):
    commands = {command.command_id: command for command in view.sync_palette_commands()}
    assert set(commands) == {"score_sync:toggle", "score_sync:tap", "score_sync:arm", "score_sync:clear"}
    commands["score_sync:toggle"].run()
    assert view.is_syncing
    for index, seconds in enumerate(MEASURE_STARTS[:3]):
        view.clock.jump(seconds)
        commands["score_sync:tap"].run()
        assert view.sync_anchors[-1].measure == index
    commands["score_sync:clear"].run()
    assert view.sync_anchors == () and view.can_undo()
    commands["score_sync:toggle"].run()
    assert not view.is_syncing and not view.anchor_handles


def test_the_sync_chip_turns_the_mode_on_and_off_and_shows_the_anchor_count(view, application):
    chip = view.sync_chip
    assert chip.isVisible() and not chip.isChecked() and not view.sync_label.isVisible()
    QTest.mouseClick(chip, Qt.MouseButton.LeftButton)
    assert view._is_syncing and chip.isChecked()
    wait_for(application, lambda: view.sync_label.text() != "")
    assert view.sync_label.text() == f"{len(view.sync_anchors)} anchors"
    QTest.mouseClick(chip, Qt.MouseButton.LeftButton)
    assert not view._is_syncing and not chip.isChecked()


def test_the_sync_menu_arms_marks_and_clears_the_anchors(view):
    view.set_syncing(True)
    view.clock.jump(2.0)
    QTest.mouseClick(view.sync_menu_button, Qt.MouseButton.LeftButton)
    assert view.sync_menu.isVisible()
    QTest.mouseClick(view.sync_menu, Qt.MouseButton.LeftButton,
                     pos=view.sync_menu.actionGeometry(view.sync_tap_action).center())
    assert view.sync_anchors
    QTest.mouseClick(view.sync_menu_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(view.sync_menu, Qt.MouseButton.LeftButton,
                     pos=view.sync_menu.actionGeometry(view.sync_clear_action).center())
    assert not view.sync_anchors


def test_the_sync_chip_is_hidden_in_notes(view):
    view.set_layout("notes")
    assert not view.sync_chip.isVisible() and not view.sync_menu_button.isVisible()


def test_the_d_key_marks_the_next_measure_in_the_window(qtbot, application, window, english, tmp_path):
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "score"))
    work = window.work_view
    messages = []
    work.message_posted.connect(messages.append)
    click_header(window, "score")
    view = work.score_view
    assert view.isVisible()
    view.set_layout("pages")
    view.set_sources(ScoreSources(FIXTURE, sync=tmp_path / "score" / "omr.sync.json"))
    wait_for(application, lambda: view.state == "ready" and view._current.engraved.layout == "pages")
    QTest.keyClick(window, Qt.Key.Key_D)
    assert view.sync_anchors == () and messages[-1].startswith("Turn on Sync")
    view.set_syncing(True)
    view.clear_sync()
    for index, seconds in enumerate(MEASURE_STARTS[:3]):
        work.controller.clock.jump(seconds)
        QTest.keyClick(window, Qt.Key.Key_D)
        assert view.sync_anchors[-1].measure == index
    assert [anchor.seconds for anchor in view.sync_anchors] == MEASURE_STARTS[:3]
    view.task.cancel()
