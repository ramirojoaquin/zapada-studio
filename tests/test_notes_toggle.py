"""Notas y espectrograma como capas independientes: el interruptor de notas en las dos vistas, su guardado por obra,
el clic derecho y el atajo."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from gpu_raster import render_scene
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtGui import QColor, QContextMenuEvent
from PySide6.QtWidgets import QApplication

from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.keyboard import HandNoteIndex
from zapada.app.viewers.piano.piano_roll import PianoRollWidget, RollLayer
from zapada.app.work import work_loader
from zapada.app.work.stage_bars import RollToolbar
from zapada.app.work.view_state import (
    DEFAULT_NOTES_VISIBLE,
    ViewSettings,
    ViewStateError,
    read_view_file,
    write_view_file,
)
from zapada.audio.playback_clock import PlaybackClock

NOTES = [{"pitch": 60, "start": 2.0, "end": 3.0, "velocity": 100, "hand": "R"}]


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


def count_lit_pixels(image) -> int:
    return sum(1 for y in range(0, image.height(), 3) for x in range(0, image.width(), 3)
               if image.pixelColor(x, y).red() > 150)


def make_scroll() -> PianoRollWidget:
    clock = PlaybackClock()
    clock.duration = 30.0
    roll = PianoRollWidget(clock)
    roll.resize(1000, 400)
    roll.set_layers([RollLayer("audio", HandNoteIndex(NOTES), QColor(240, 80, 80))])
    clock.jump(2.5)
    return roll


def test_la_vista_scroll_oculta_las_notas_sin_perder_las_capas(qtbot):
    roll = make_scroll()
    with_notes = render_scene(roll)
    roll.set_notes_visible(False)
    without_notes = render_scene(roll)
    assert len(roll.layers) == 1
    assert with_notes != without_notes
    roll.set_notes_visible(True)
    assert render_scene(roll) == with_notes


def test_la_vista_falling_oculta_las_notas_sin_perder_la_fuente(qtbot):
    roll = FallingRollWidget()
    roll.resize(1040, 400)
    roll.set_geometry_mode("full")
    roll.set_notes(HandNoteIndex(NOTES))
    roll.set_lookahead(4)
    roll.set_time(0.0)
    with_notes = render_scene(roll)
    roll.set_notes_visible(False)
    without_notes = render_scene(roll)
    assert count_lit_pixels(with_notes) > count_lit_pixels(without_notes)
    assert len(roll._index) == 1
    roll.set_notes_visible(True)
    assert render_scene(roll) == with_notes


def test_con_las_dos_capas_apagadas_solo_queda_la_grilla(qtbot):
    for roll in (make_scroll(), FallingRollWidget()):
        roll.resize(800, 300)
        roll.set_notes_visible(False)
        roll.set_spectrogram_visible(False)
        assert not render_scene(roll).isNull()


def clic_derecho(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def test_el_interruptor_de_notas_empieza_activo_y_el_clic_derecho_lo_restablece(qtbot):
    barra = RollToolbar()
    qtbot.addWidget(barra)
    assert barra.notes_check.isChecked() is DEFAULT_NOTES_VISIBLE
    barra.notes_check.setChecked(False)
    clic_derecho(barra.notes_check)
    assert barra.notes_check.isChecked() is DEFAULT_NOTES_VISIBLE
    assert "Right click: reset" in barra.notes_check.toolTip()


def test_atajo_del_interruptor_de_notas():
    assert SHORTCUTS_BY_ID["toggle_notes"].keys == ("N",)
    assert len([spec for spec in SHORTCUTS if spec.keys == ("N",)]) == 1


def test_view_json_guarda_y_lee_las_notas_visibles(tmp_path):
    path = tmp_path / "view.json"
    assert read_view_file(path).is_notes_visible is True
    write_view_file(path, ViewSettings(is_notes_visible=False))
    assert json.loads(path.read_text())["roll"]["notes_visible"] is False
    assert read_view_file(path).is_notes_visible is False
    path.write_text(json.dumps({"version": 1, "roll": {"notes_visible": "no"}}))
    with pytest.raises(ViewStateError):
        read_view_file(path)


def make_work(root: Path) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "obra.json").write_text(json.dumps({"title": root.name, "duration": 30.0}), encoding="utf-8")
    (transcription / "midi" / "audio.notes.json").write_text(
        json.dumps({"version": 1, "notes": NOTES, "pedal": []}), encoding="utf-8")
    return root


@pytest.fixture
def view(qtbot, tmp_path):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    widget = WorkView(JobQueue(), settings)
    qtbot.addWidget(widget)
    yield widget
    widget.shutdown()


def test_la_obra_recuerda_las_notas_apagadas_y_las_dos_vistas_la_siguen(qtbot, view, tmp_path):
    root = make_work(tmp_path / "obra")
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=15000)
    assert view.checked_state("toggle_notes") is True
    view.callbacks()["toggle_notes"]()
    assert view.checked_state("toggle_notes") is False
    assert view.roll.is_notes_visible is False and view.falling.is_notes_visible is False
    assert len(view.roll.layers) == 1
    assert read_view_file(root / "Transcripcion" / "view.json").is_notes_visible is False

    view.close_work()
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=15000)
    assert view.notes_check.isChecked() is False
    assert view.roll.is_notes_visible is False and view.falling.is_notes_visible is False
