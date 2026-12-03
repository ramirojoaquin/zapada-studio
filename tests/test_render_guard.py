"""Un error al dibujar un visor se registra una vez, deja al visor en estado de error y no se repite por cuadro (el
cierre de la app por el visor de guitarra con notas de más cuerdas que su afinación, 2026-12-03)."""
from __future__ import annotations

import logging

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from zapada.app.clock import PlaybackClock
from zapada.app.gpu import QuadBatch
from zapada.app.string_notes import build_fretted_notes
from zapada.app.string_viewer import GUITAR_KIND, StringScene, StringSceneError, StringViewerWidget
from zapada.app.tablature import instrument_neck
from zapada.instruments.catalog import load_catalog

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
