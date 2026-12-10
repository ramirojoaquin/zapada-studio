"""Transposición visual: notas, teclas encendidas, espectrograma y rango siguen al audio sin tocar lo guardado."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from gpu_raster import render_scene
from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest

from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.falling_roll import FallingRollWidget, build_note_quads
from zapada.app.viewers.piano.key_geometry import KeyGeometry
from zapada.app.viewers.piano.keyboard import KeyboardWidget
from zapada.app.viewers.piano.piano_roll import KEYBOARD_WIDTH, PianoRollWidget, RollLayer
from zapada.app.viewers.piano.spectrogram import SpectrogramInfo, SpectrogramTiles, bin_columns, key_centers
from zapada.app.work import work_loader
from zapada.app.work.notes_statistics import compute_statistics
from zapada.audio.playback_clock import PlaybackClock
from zapada.transcription.notes_io import (
    hands_file_for,
    read_hand_overrides,
    read_midi_file,
    write_midi_file,
    write_notes_file,
)

NOTES = [
    {"pitch": 48, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "L"},
    {"pitch": 60, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "R"},
    {"pitch": 72, "start": 2.5, "end": 3.3, "velocity": 80, "hand": "R"},
]
INFO = SpectrogramInfo(duration=10.0, pixels_per_second=40.0, tile_seconds=10.0, tiles=("a.png",))
BUTTON = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def make_roll(notes, clock=None) -> PianoRollWidget:
    roll = PianoRollWidget(clock or PlaybackClock())
    roll.resize(900, 500)
    roll.set_layers([RollLayer("audio", HandNoteIndex(notes), QColor("red"), is_hand_colored=True)])
    return roll


def make_falling(notes) -> FallingRollWidget:
    falling = FallingRollWidget()
    falling.resize(1040, 400)
    falling.set_geometry_mode("full")
    falling.set_notes(HandNoteIndex(notes))
    return falling


def roll_rects(roll: PianoRollWidget) -> np.ndarray:
    return roll._note_rects(roll.layers[0])[1]


@pytest.mark.parametrize("semitones", [2, -3])
def test_el_rollo_corre_las_notas_en_vertical_y_no_en_horizontal(qtbot, semitones):
    roll = make_roll(NOTES)
    roll.clock.jump(2.0)
    before = roll_rects(roll)
    roll.set_transpose(semitones)
    after = roll_rects(roll)
    row_height = roll.plot_rect().height() / 88
    assert np.allclose(after[:, 1], before[:, 1] - semitones * row_height)
    assert np.allclose(after[:, [0, 2, 3]], before[:, [0, 2, 3]])
    roll.set_transpose(0)
    assert np.allclose(roll_rects(roll), before)


@pytest.mark.parametrize("semitones", [2, -3])
def test_la_cascada_corre_las_notas_a_la_columna_de_la_tecla_transpuesta(qtbot, semitones):
    falling = make_falling(NOTES)
    falling.set_lookahead(4)
    falling.set_time(2.0)
    columns = falling._key_columns()
    falling.set_transpose(semitones)
    visible = falling._index.take(falling._index.visible_positions(2.0, 6.0))
    expected = columns.x[visible.pitches.astype(np.int64) + semitones - 21] + 1.0
    assert np.allclose(visible_quads(falling)[:, 0], expected)


def test_las_teclas_encendidas_siguen_la_transposicion_y_las_que_salen_del_teclado_se_omiten():
    keyboard = KeyboardWidget()
    keyboard.set_notes(HandNoteIndex([*NOTES, {"pitch": 108, "start": 2.0, "end": 3.0, "velocity": 80, "hand": "R"}]),
                       HandNoteIndex([{"pitch": 50, "start": 2.0, "end": 3.0, "velocity": 80, "hand": "R"}]))
    assert set(keyboard._lit_keys(2.2)) == {60, 108}
    keyboard.set_transpose(2)
    assert set(keyboard._lit_keys(2.2)) == {62}
    assert keyboard._compare_pitches(2.2) == {52}
    keyboard.set_transpose(-3)
    assert set(keyboard._lit_keys(2.2)) == {57, 105} and keyboard._compare_pitches(2.2) == {47}
    keyboard.set_transpose(0)
    assert set(keyboard._lit_keys(2.2)) == {60, 108}


def test_notas_fuera_de_las_88_teclas_no_se_dibujan_ni_rompen_nada(qtbot):
    edge = [{"pitch": 21, "start": 1.0, "end": 3.0, "velocity": 80, "hand": "L"},
            {"pitch": 108, "start": 1.0, "end": 3.0, "velocity": 80, "hand": "R"}]
    roll, falling = make_roll(edge), make_falling(edge)
    for widget in (roll, falling):
        widget.set_transpose(-1)
    roll.clock.jump(2.0)
    falling.set_time(2.0)
    falling.set_lookahead(4)
    roll.set_spectrogram_visible(True)
    render_scene(roll)
    render_scene(falling)
    assert len(visible_rects(roll)) == 1
    assert len(visible_quads(falling)) == 1
    for widget in (roll, falling):
        widget.set_transpose(1)
    assert len(visible_rects(roll)) == 1 and len(visible_quads(falling)) == 1
    both_out = [{**edge[0], "pitch": 21}, {**edge[0], "pitch": 22}]
    roll_out, falling_out = make_roll(both_out), make_falling(both_out)
    for widget in (roll_out, falling_out):
        widget.set_transpose(-3)
    roll_out.clock.jump(2.0)
    falling_out.set_time(2.0)
    falling_out.set_lookahead(4)
    render_scene(roll_out)
    render_scene(falling_out)
    assert len(visible_rects(roll_out)) == 0 and len(visible_quads(falling_out)) == 0


def visible_rects(roll: PianoRollWidget) -> np.ndarray:
    plot = roll.plot_rect()
    return np.array([rect for rect in roll_rects(roll) if rect[1] >= plot.top() - 0.5
                     and rect[1] + rect[3] <= plot.bottom() + 0.5])


def visible_quads(falling: FallingRollWidget) -> np.ndarray:
    visible = falling._index.take(falling._index.visible_positions(2.0, 6.0))
    quads = build_note_quads(visible, falling._key_columns(), 2.0, 400.0, 4.0, 0, False, falling._note_colors(),
                             falling.transpose_semitones)
    return quads.rects


@pytest.mark.parametrize("semitones", [2, -3])
def test_los_bins_del_espectrograma_en_la_cascada_se_corren_semitonos_completos(semitones):
    geometry = KeyGeometry.full(1760)
    pitches = range(21, 109)
    centers = key_centers([geometry.edge_position(p, "left") for p in pitches],
                          [geometry.edge_position(p, "right") for p in pitches])
    base_left, base_right = bin_columns(INFO, centers, geometry.width)
    left, right = bin_columns(INFO, centers, geometry.width, semitones)
    shift = 3 * semitones
    # El bin i transpuesto ocupa donde estaba el bin i + 3 n sin transponer (sin contar los de las puntas).
    index = np.arange(3, len(left) - 3)
    index = index[(index + shift >= 3) & (index + shift < len(left) - 3)]
    assert len(index) > 100
    assert np.allclose(left[index], base_left[index + shift])
    assert np.allclose(right[index], base_right[index + shift])


def test_los_bins_que_salen_del_teclado_quedan_sin_ancho():
    geometry = KeyGeometry.full(1760)
    pitches = range(21, 109)
    centers = key_centers([geometry.edge_position(p, "left") for p in pitches],
                          [geometry.edge_position(p, "right") for p in pitches])
    left, right = bin_columns(INFO, centers, geometry.width, 12)
    assert (right <= left)[-3 * 12 + 3:].all()
    left, right = bin_columns(INFO, centers, geometry.width, -12)
    assert (right <= left)[:3 * 12 - 3].all()


@pytest.mark.parametrize("semitones", [2, -3])
def test_el_espectrograma_del_rollo_se_corre_semitonos_hacia_arriba(qtbot, tmp_path, semitones):
    tiles = SpectrogramTiles(tmp_path, INFO)
    tiles._cache[0] = QImage(400, 264, QImage.Format.Format_RGBA8888)
    plot = QRectF(KEYBOARD_WIDTH, 18, 800, 440)
    base = tiles.placements(plot, 0.0, 8.0)[0]
    moved = tiles.placements(plot, 0.0, 8.0, semitones)[0]
    assert moved.target[1] == pytest.approx(base.target[1] - semitones * plot.height() / 88)
    assert moved.target[3] == pytest.approx(base.target[3]) and moved.uv == base.uv


def make_work(root: Path) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "obra.json").write_text(json.dumps({"title": root.name, "duration": 10.0}), encoding="utf-8")
    write_notes_file(transcription / "midi" / "audio.notes.json", "audio", NOTES, [])
    write_midi_file(transcription / "midi" / "audio.mid", NOTES, [])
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


def open_work(qtbot, view, root: Path) -> None:
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=15000)
    view.source_combo.setCurrentIndex(view.source_combo.findData("audio"))
    view.source_combo.activated.emit(view.source_combo.currentIndex())
    qtbot.waitUntil(lambda: view.hand_editor.index is not None and len(view.hand_editor.index) == 3, timeout=15000)
    view.controller.clock.jump(2.0)


def test_el_cambio_de_transposicion_llega_a_todas_las_vistas_y_ctrl_0_la_restaura(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    callbacks = view.callbacks()
    callbacks["transpose_up"]()
    callbacks["transpose_up"]()
    views = (view.roll, view.falling, view.keyboard, view.stage.overlay_keyboard, view.stage.floating_keyboard.keyboard)
    assert [widget.transpose_semitones for widget in views] == [2] * 5
    assert view.statistics_bar.primary.range.label.text() == "D3 to D5"
    assert set(view.keyboard._lit_keys(2.2)) == {62}
    callbacks["transpose_reset"]()
    assert [widget.transpose_semitones for widget in views] == [0] * 5
    assert view.statistics_bar.primary.range.label.text() == "C3 to C5"
    assert set(view.keyboard._lit_keys(2.2)) == {60}
    view.transport.transpose_step_requested.emit(-3)
    assert view.roll.transpose_semitones == -3 and view.statistics_bar.primary.range.label.text() == "A2 to A4"


def test_estadisticas_muestran_el_rango_transpuesto():
    statistics = compute_statistics("audio", QColor("red"), np.array([0.0]), np.array([1.0]), np.array([60, 72]),
                                    np.array([1, 1]), 2)
    assert (statistics.lowest_pitch, statistics.highest_pitch) == (62, 74)


def test_con_transposicion_la_seleccion_sigue_a_la_nota_y_el_override_se_guarda_con_la_altura_original(
        qtbot, view, tmp_path):
    root = make_work(tmp_path / "obra")
    open_work(qtbot, view, root)
    view.controller.set_transpose(2)
    roll = view.roll
    positions, rects = roll._note_rects(roll._editable_layer())
    x, y, width, height = rects[list(positions).index(0)]
    QTest.mouseClick(roll, BUTTON, NO_MODIFIER, QPoint(int(x + width / 2), int(y + height / 2)))
    assert list(view.hand_editor.selected_positions()) == [0]
    # Donde estaba la nota sin transponer ya no hay nada que elegir.
    assert roll.note_at(QPointF(x + width / 2, y + 2 * roll.plot_rect().height() / 88 + height / 2)) is None
    view.callbacks()["hand_right"]()
    midi = root / "Transcripcion" / "midi" / "audio.mid"
    saved = read_hand_overrides(hands_file_for(root / "Transcripcion" / "midi" / "audio.notes.json"))
    assert [(entry.pitch, entry.hand) for entry in saved.entries()] == [(48, "R")]
    exported, _ = read_midi_file(midi)
    assert sorted(note["pitch"] for note in exported) == [48, 60, 72]
    assert [int(pitch) for pitch in view.hand_editor.index.pitches] == [48, 60, 72]


def test_con_transposicion_la_cascada_elige_la_nota_bajo_el_clic(qtbot, view, tmp_path):
    open_work(qtbot, view, make_work(tmp_path / "obra"))
    view.stage.set_roll_mode("falling")
    view.controller.clock.jump(0.5)
    qtbot.waitUntil(lambda: view.falling.isVisible() and view.falling.height() > 100)
    view.controller.set_transpose(-3)
    falling = view.falling
    positions, quads = falling._editable_quads(falling.current_time())
    x, y, width, height = quads.rects[list(positions[quads.kept]).index(1)]
    QTest.mouseClick(falling, BUTTON, NO_MODIFIER, QPoint(int(x + width / 2), int(y + height / 2)))
    assert list(view.hand_editor.selected_positions()) == [1]
