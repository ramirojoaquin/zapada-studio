"""Un error al dibujar un visor se registra una vez, deja al visor en estado de error y no se repite por cuadro (el
cierre de la app por el visor de guitarra con notas de más cuerdas que su afinación, 2026-12-03)."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.drums.drum_viewer import DrumHits, DrumWidget
from zapada.app.viewers.piano.keyboard import KeyboardWidget
from zapada.app.viewers.piano.piano_roll import PianoRollWidget
from zapada.app.viewers.strings.string_viewer import GUITAR_KIND, StringScene, StringSceneError, StringViewerWidget
from zapada.app.viewers.strings.tablature import TablatureWidget
from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_viewer import VoiceNotes, VoiceWidget
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.catalog import load_catalog
from zapada.instruments.string_notes import build_fretted_notes
from zapada.instruments.tablature import TabNotes, instrument_neck

CATALOG = load_catalog()


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def guitar_scene(instrument_id: str = "guitar") -> StringScene:
    instrument = CATALOG.get(instrument_id)
    neck = instrument_neck(instrument)
    starts = np.array([0.0, 0.5, 1.0])
    notes = build_fretted_notes(starts, starts + 0.4, np.array([40, 64, 45]), instrument, 0, neck)
    return StringScene(notes, neck.tuning, 0, neck.frets, False)


def mismatched_scene() -> StringScene:
    """Notas de la guitarra de 6 cuerdas sobre la afinación de un bajo de 4."""
    scene = guitar_scene()
    scene.tuning = instrument_neck(CATALOG.get("bass-4-string")).tuning
    assert int(scene.notes.strings.max()) >= len(scene.tuning)
    return scene


@pytest.fixture
def viewer():
    widget = StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND)
    widget.resize(900, 400)
    return widget


def test_la_escena_coherente_dibuja(viewer, caplog):
    viewer.set_string_scene(guitar_scene())
    assert viewer.paint_guarded(QuadBatch())
    assert viewer.render_error == ""
    assert not caplog.records


def test_sin_afinacion_todavia_no_dibuja_ni_falla(viewer):
    assert viewer.paint_guarded(QuadBatch())
    assert viewer.render_error == ""


def test_las_notas_fuera_de_la_afinacion_son_un_error_de_datos(viewer):
    viewer.set_string_scene(mismatched_scene())
    with pytest.raises(StringSceneError, match="cuerda 5"):
        viewer.paint_scene(QuadBatch(), viewer.renderer)


def test_un_error_al_dibujar_se_registra_una_vez_y_el_visor_queda_en_error(viewer, caplog):
    viewer.set_string_scene(mismatched_scene())
    with caplog.at_level(logging.ERROR):
        results = [viewer.paint_guarded(QuadBatch()) for _ in range(30)]
    assert results == [False] * 30
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "StringViewerWidget" in errors[0].getMessage()
    assert "afinación (28, 33, 38, 43)" in errors[0].getMessage()
    assert "cuerda 5" in viewer.render_error


def test_el_aviso_del_visor_se_ve_y_se_va_cuando_cambian_los_datos(viewer):
    viewer.show()
    viewer.set_string_scene(mismatched_scene())
    viewer.paint_guarded(QuadBatch())
    viewer._show_render_error()
    assert viewer._error_label.isVisible()
    viewer.set_string_scene(guitar_scene())
    assert viewer.render_error == ""
    assert not viewer._error_label.isVisible()
    assert viewer.paint_guarded(QuadBatch())


def test_sin_afinacion_el_tablero_viejo_fallaba_con_indexerror(viewer):
    """La causa del cierre: con la afinación vacía `board()` arma 1 cuerda y `_paint_board` lee `tuning[0]`."""
    assert viewer.scene.tuning == ()
    board = viewer.board(0)
    assert len(board.string_ys) == 1
    with pytest.raises(IndexError):
        viewer._paint_board(QuadBatch(), board, 1.0, 0.0, np.zeros(0, dtype=np.int64), None)


def test_sin_afinacion_el_visor_dice_que_falta_y_que_hacer(viewer):
    batch = QuadBatch()
    assert viewer.paint_guarded(batch)
    assert viewer.render_error == ""
    assert len(batch) > 0


def failing_paint(batch, renderer):
    raise ValueError("bad data")


def tablature_with_new_data(clock):
    widget = TablatureWidget(clock)
    return widget, lambda: widget.set_tab(TabNotes(), (40, 45, 50, 55, 59, 64))


def drums_with_new_data(clock):
    widget = DrumWidget(clock)
    return widget, lambda: widget.set_hits(DrumHits())


def voice_with_new_data(clock):
    widget = VoiceWidget(clock)
    return widget, lambda: widget.set_voice(VoiceNotes(), None)


def roll_with_new_data(clock):
    widget = PianoRollWidget(clock)
    return widget, lambda: widget.set_layers([])


def karaoke_with_new_data(clock):
    widget = KaraokeWidget(clock)
    return widget, lambda: widget.set_lines([])


def keyboard_with_new_data(clock):
    widget = KeyboardWidget(clock)
    return widget, lambda: widget.set_notes(None)


@pytest.mark.parametrize("build", [tablature_with_new_data, drums_with_new_data, voice_with_new_data,
                                   roll_with_new_data, karaoke_with_new_data, keyboard_with_new_data])
def test_a_viewer_in_error_draws_again_when_its_part_changes(build, qtbot, monkeypatch):
    widget, give_new_data = build(PlaybackClock(10.0))
    qtbot.addWidget(widget)
    widget.resize(600, 300)
    widget.show()
    monkeypatch.setattr(widget, "paint_scene", failing_paint)
    assert not widget.paint_guarded(QuadBatch())
    qtbot.waitUntil(lambda: widget._error_label is not None and widget._error_label.isVisible())
    monkeypatch.undo()
    give_new_data()
    assert widget.render_error == ""
    assert not widget._error_label.isVisible()
    assert widget.paint_guarded(QuadBatch())


def test_a_pipeline_that_cannot_be_created_leaves_the_viewer_in_error_once(qtbot, monkeypatch, caplog):
    widget, give_new_data = tablature_with_new_data(PlaybackClock(10.0))
    qtbot.addWidget(widget)

    def missing_shader(rhi, pass_descriptor):
        raise OSError("quad.vert.qsb is missing")

    monkeypatch.setattr(widget.renderer, "ensure", missing_shader)
    monkeypatch.setattr(widget, "rhi", lambda: None)
    monkeypatch.setattr(widget, "renderTarget", lambda: SimpleNamespace(renderPassDescriptor=lambda: None))
    with caplog.at_level(logging.ERROR):
        widget.initialize(None)
        widget.initialize(None)
    assert len([record for record in caplog.records if record.levelno >= logging.ERROR]) == 1
    assert "quad.vert.qsb" in widget.render_error
    give_new_data()
    assert "quad.vert.qsb" in widget.render_error
    assert not widget.renderer.is_ready
