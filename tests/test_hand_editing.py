"""Corrección manual de manos: selección con el mouse en el rollo y en la cascada, atajos, menú, deshacer,
guardado, barra de estadísticas y exportación. Los clics son eventos reales de QTest."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HandNoteIndex, build_note_arrays
from zapada.app.viewers.piano.hand_editing import HandEditor, finish_gesture, select_for_context_menu
from zapada.app.viewers.piano.note_selection import GESTURE_IDLE, PointerGesture
from zapada.app.work import work_loader
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.transcription.notes_io import hands_file_for, read_hand_overrides, read_midi_file, write_notes_file

NOTES = [
    {"pitch": 48, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "L"},
    {"pitch": 60, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "R"},
    {"pitch": 72, "start": 2.5, "end": 3.3, "velocity": 80, "hand": "R"},
]
LEFT = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier
BUTTON = Qt.MouseButton.LeftButton


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def make_work(root: Path) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "obra.json").write_text(json.dumps({"title": root.name, "duration": 10.0}), encoding="utf-8")
    write_notes_file(transcription / "midi" / "audio.notes.json", "audio", NOTES, [])
    return root


@pytest.fixture
def view(qtbot, tmp_path):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    widget = WorkView(JobQueue(), settings)
    qtbot.addWidget(widget)
    widget.resize(1400, 900)
    widget.show()
    yield widget
    widget.shutdown()


def choose_audio(qtbot, view) -> None:
    view.source_combo.setCurrentIndex(view.source_combo.findData("audio"))
    view.source_combo.activated.emit(view.source_combo.currentIndex())
    qtbot.waitUntil(lambda: view.hand_editor.index is not None and len(view.hand_editor.index) == 3, timeout=15000)


def open_work(qtbot, view, root: Path) -> None:
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=15000)
    choose_audio(qtbot, view)
    view.controller.clock.jump(2.0)


def hands(view) -> list[int]:
    return [int(code) for code in view.hand_editor.index.hands]


def roll_point(view, position: int) -> QPoint:
    positions, rects = view.roll._note_rects(view.roll._editable_layer())
    x, y, width, height = rects[list(positions).index(position)]
    return QPoint(int(x + width / 2), int(y + height / 2))


def falling_point(view, position: int) -> QPoint:
    positions, quads = view.falling._editable_quads(view.falling.current_time())
    x, y, width, height = quads.rects[list(positions[quads.kept]).index(position)]
    return QPoint(int(x + width / 2), int(y + height / 2))


def drag_box(widget, modifier, points: list[QPoint]) -> None:
    xs, ys = [point.x() for point in points], [point.y() for point in points]
    start, end = QPoint(min(xs) - 8, min(ys) - 8), QPoint(max(xs) + 8, max(ys) + 8)
    QTest.mousePress(widget, BUTTON, modifier, start)
    QTest.mouseMove(widget, end)
    QTest.mouseRelease(widget, BUTTON, modifier, end)


def test_editor_seleccion_mover_intercambiar_y_deshacer(tmp_path):
    notes_path = tmp_path / "audio.notes.json"
    write_notes_file(notes_path, "audio", NOTES, [])
    index = HandNoteIndex.from_arrays(build_note_arrays(NOTES))
    editor = HandEditor()
    editor.bind(index, HandOverrideSet(), notes_path)
    editor.select([0, 1])
    editor.select([1], "toggle")
    assert list(editor.selected_positions()) == [0]
    editor.select([2], "add")
    assert editor.selected_hand_counts() == (1, 1)
    assert editor.move_selection(HAND_RIGHT) and list(index.hands) == [HAND_RIGHT] * 3
    assert not editor.move_selection(HAND_RIGHT)
    assert editor.swap_selection() and list(index.hands) == [HAND_LEFT, HAND_RIGHT, HAND_LEFT]
    assert len(read_hand_overrides(hands_file_for(notes_path))) == 2
    assert editor.undo() and list(index.hands) == [HAND_RIGHT] * 3
    assert editor.undo() and list(index.hands) == [HAND_LEFT, HAND_RIGHT, HAND_RIGHT]
    assert not hands_file_for(notes_path).exists()
    assert not editor.undo()
    assert editor.redo() and editor.redo() and not editor.redo()
    assert list(index.hands) == [HAND_LEFT, HAND_RIGHT, HAND_LEFT]
    editor.clear()
    assert not editor.has_selection()


def test_clic_y_rectangulo_en_el_rollo(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    editor, roll = view.hand_editor, view.roll
    points = [roll_point(view, position) for position in range(3)]
    QTest.mouseClick(roll, BUTTON, LEFT, points[1])
    assert list(editor.selected_positions()) == [1]
    QTest.mouseClick(roll, BUTTON, SHIFT, points[2])
    assert list(editor.selected_positions()) == [1, 2]
    QTest.mouseClick(roll, BUTTON, SHIFT, points[1])
    assert list(editor.selected_positions()) == [2]
    QTest.mouseClick(roll, BUTTON, LEFT, points[0])
    assert list(editor.selected_positions()) == [0]
    drag_box(roll, CTRL, points)
    assert list(editor.selected_positions()) == [0, 1, 2]
    view.callbacks()["exit_fullscreen"]()
    assert not editor.has_selection()
    assert roll.note_at(QPointF(roll.width() - 3, 3)) is None


def test_clic_y_rectangulo_en_la_cascada(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    view.stage.set_roll_mode("falling")
    view.controller.clock.jump(0.5)
    qtbot.waitUntil(lambda: view.falling.isVisible() and view.falling.height() > 100)
    editor, falling = view.hand_editor, view.falling
    points = [falling_point(view, position) for position in range(3)]
    QTest.mouseClick(falling, BUTTON, LEFT, points[1])
    assert list(editor.selected_positions()) == [1]
    QTest.mouseClick(falling, BUTTON, SHIFT, points[2])
    assert list(editor.selected_positions()) == [1, 2]
    drag_box(falling, CTRL, points)
    assert list(editor.selected_positions()) == [0, 1, 2]


def test_atajos_barra_estadisticas_y_persistencia(qtbot, view, tmp_path):
    root = make_work(tmp_path / "obra")
    open_work(qtbot, view, root)
    editor = view.hand_editor
    assert not view.stage.selection_bar.isVisible()
    QTest.mouseClick(view.roll, BUTTON, LEFT, roll_point(view, 1))
    assert view.stage.selection_bar.isVisible()
    assert view.statistics_bar.primary.left.label.text() == "Left 1"
    callbacks = view.callbacks()
    hand_ids = {"hand_left", "hand_right", "hand_swap", "undo_hands", "redo_hands", "clear_selection"}
    assert hand_ids <= set(SHORTCUTS_BY_ID) and hand_ids <= set(callbacks)
    callbacks["hand_left"]()
    assert hands(view) == [HAND_LEFT, HAND_LEFT, HAND_RIGHT]
    assert view.statistics_bar.primary.left.label.text() == "Left 2"
    assert view.statistics_bar.primary.right.label.text() == "Right 1"
    callbacks["hand_swap"]()
    assert hands(view) == [HAND_LEFT, HAND_RIGHT, HAND_RIGHT]
    assert view.statistics_bar.primary.left.label.text() == "Left 1"
    callbacks["undo_hands"]()
    assert view.statistics_bar.primary.left.label.text() == "Left 2"
    callbacks["redo_hands"]()
    assert hands(view) == [HAND_LEFT, HAND_RIGHT, HAND_RIGHT]
    # Ctrl+Z de la obra (Edit > Undo) deshace la última corrección de mano si fue lo último que se hizo.
    callbacks["undo"]()
    assert hands(view) == [HAND_LEFT, HAND_LEFT, HAND_RIGHT]
    callbacks["redo"]()
    assert hands(view) == [HAND_LEFT, HAND_RIGHT, HAND_RIGHT]
    callbacks["clear_selection"]()
    assert not editor.has_selection() and not view.stage.selection_bar.isVisible()
    saved = root / "Transcripcion" / "midi" / "audio.hands.json"
    assert [(entry.pitch, entry.hand) for entry in read_hand_overrides(saved).entries()] == [(60, "R")]
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=15000)
    choose_audio(qtbot, view)
    assert hands(view) == [HAND_LEFT, HAND_RIGHT, HAND_RIGHT]


def test_menu_contextual_y_el_mid_usa_las_manos_corregidas(qtbot, view, tmp_path):
    root = make_work(tmp_path / "obra")
    midi = root / "Transcripcion" / "midi" / "audio.mid"
    from zapada.transcription.notes_io import write_midi_file
    write_midi_file(midi, NOTES, [])
    open_work(qtbot, view, root)
    QTest.mouseClick(view.roll, BUTTON, LEFT, roll_point(view, 2))
    assert [action.text() for action in view.hand_menu.actions()] == [
        "Move to left hand", "Move to right hand", "Swap hands"]
    view.hand_menu.actions()[0].trigger()
    assert hands(view) == [HAND_LEFT, HAND_RIGHT, HAND_LEFT]
    exported, _ = read_midi_file(midi)
    assert {note["pitch"]: note["hand"] for note in exported}[72] == "L"


def test_esc_con_la_ventana_limpia_la_seleccion_sin_pantalla_completa(qtbot, tmp_path, monkeypatch):
    from zapada.app import main_window
    from zapada.works import library

    monkeypatch.setattr(library, "find_works", lambda: [])
    settings = AppSettings(QSettings(str(tmp_path / "ventana.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    window.resize(1400, 900)
    window.show()
    qtbot.waitExposed(window)
    open_work(qtbot, window.work_view, make_work(tmp_path / "obra"))
    window.stack.setCurrentWidget(window.work_view)
    window._update_action_state()
    editor = window.work_view.hand_editor
    editor.select([0, 1], "replace")
    window.actions_by_id["exit_fullscreen"].trigger()
    assert not editor.has_selection()


def test_la_barra_de_seleccion_flota_sobre_el_rollo_sin_ensanchar_la_barra_de_herramientas(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    toolbar, bar, stack = view.stage.roll_toolbar, view.stage.selection_bar, view.stage.roll_stack
    width_without_selection = toolbar.minimumSizeHint().width()
    view.hand_editor.select([0, 1], "replace")
    qtbot.waitUntil(bar.isVisible)
    assert bar.parentWidget() is stack
    assert toolbar.minimumSizeHint().width() == width_without_selection
    assert stack.rect().contains(bar.geometry())
    assert abs(bar.geometry().center().x() - stack.rect().center().x()) <= 1


def test_la_barra_de_seleccion_muestra_el_resumen_completo(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    bar = view.stage.selection_bar
    view.hand_editor.select([0, 1, 2], "replace")
    qtbot.waitUntil(bar.isVisible)
    assert bar.width() >= bar.sizeHint().width()
    assert bar.summary_label.width() >= bar.summary_label.sizeHint().width()
    view.hand_editor.select([1], "replace")
    assert bar.width() >= bar.sizeHint().width()


def test_la_barra_de_seleccion_sigue_encima_al_cambiar_de_vista(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    bar, stack = view.stage.selection_bar, view.stage.roll_stack
    view.hand_editor.select([0, 1], "replace")
    for mode in ("falling", "scroll", "falling"):
        view.stage.set_roll_mode(mode)
        assert stack.children()[-1] is bar


def test_a_finished_gesture_selects_or_clears_and_a_right_click_selects_the_note():
    index = HandNoteIndex.from_arrays(build_note_arrays(NOTES))
    editor = HandEditor()
    editor.bind(index, HandOverrideSet(), None)
    gesture = PointerGesture()
    gesture.begin(QPointF(0, 0), LEFT, 1)
    finish_gesture(editor, gesture, lambda _box: np.zeros(0, dtype=np.int64), QPointF(0, 0))
    assert list(editor.selected_positions()) == [1] and gesture.kind == GESTURE_IDLE
    gesture.begin(QPointF(0, 0), SHIFT, None)
    gesture.move(QPointF(20, 20))
    finish_gesture(editor, gesture, lambda _box: np.array([0, 2]), QPointF(20, 20))
    assert list(editor.selected_positions()) == [0, 1, 2]
    gesture.begin(QPointF(0, 0), LEFT, None)
    finish_gesture(editor, gesture, lambda _box: np.zeros(0, dtype=np.int64), QPointF(0, 0))
    assert not editor.has_selection()
    assert select_for_context_menu(editor, 2) and list(editor.selected_positions()) == [2]
    assert not select_for_context_menu(HandEditor(), None)
