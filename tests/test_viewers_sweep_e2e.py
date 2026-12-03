"""Barrido de visores con clics reales: cada parte de la obra con cada visor del menú Visor, dibujando el cuadro de
todos los visores a la vista en distintos momentos, sin errores en el log ni visores en estado de error. Usa la obra
de banda de test_stage_e2e y, si está, una copia de una obra real (ZAPADA_REAL_WORK)."""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import pytest

from test_stage_e2e import (  # noqa: F401 (fixtures de la ventana)
    click_in_popup, english, open_part_menu, open_work, process_pool, window,
)
from test_string_viewers_e2e import choose_viewer, make_strings_work
from zapada.app.gpu import QuadBatch, RhiCanvas
from zapada.app.view_state import STRING_VIEWERS, VIEWERS

SAMPLE_TIMES = (0.0, 0.6, 1.2, 2.0, 4.0, 9.0)
REAL_WORK = Path(os.environ.get(
    "ZAPADA_REAL_WORK", "<ruta local>"))


def pick_part(qtbot, window, track: str) -> None:
    current = window.work_view.stage.shown_viewers()[0]
    click_in_popup(open_part_menu(qtbot, window, current).rows[track])
    qtbot.wait(30)


def paint_shown_canvases(window, moments: tuple[float, ...]) -> list[str]:
    """Dibuja el cuadro de cada visor a la vista en cada momento; devuelve los que quedaron en error."""
    failed: list[str] = []
    for canvas in window.work_view.stage.findChildren(RhiCanvas):
        if not canvas.isVisible():
            continue
        for moment in moments:
            clock = getattr(canvas, "clock", None)
            if clock is not None:
                clock.jump(moment)
            canvas.paint_guarded(QuadBatch())
        if canvas.render_error:
            failed.append(f"{type(canvas).__name__}: {canvas.render_error}")
    return failed


def sweep(qtbot, window, caplog, viewers: tuple[str, ...]) -> int:
    view = window.work_view
    swept = 0
    for part in view.stage_slots.parts:
        for viewer in viewers:
            pick_part(qtbot, window, part.track)
            current = view.stage.shown_viewers()[0]
            if current != viewer and view.stage_slots.viewer_menu.action_for(viewer) is not None:
                choose_viewer(qtbot, window, viewer, current)
                qtbot.wait(30)
            assert paint_shown_canvases(window, SAMPLE_TIMES) == [], (part.track, viewer)
            swept += 1
    drawing_errors = [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR
                      and not record.getMessage().startswith("No hay proxy")]
    assert not drawing_errors
    return swept


def test_cada_visor_de_cuerdas_en_cada_parte_dibuja_sin_errores(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    assert sweep(qtbot, window, caplog, STRING_VIEWERS) > 0


def test_todos_los_visores_en_cada_parte_dibujan_sin_errores(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    assert sweep(qtbot, window, caplog, VIEWERS) > 0


@pytest.mark.skipif(not REAL_WORK.is_dir(), reason="falta la copia de la obra real")
def test_la_obra_real_dibuja_todos_los_visores_en_cada_parte(qtbot, window, tmp_path, caplog):
    root = shutil.copytree(REAL_WORK, tmp_path / "obra",
                           ignore=shutil.ignore_patterns("*.flac", "original.mkv", "audio.wav"))
    open_work(qtbot, window, root)
    assert sweep(qtbot, window, caplog, VIEWERS) > 0


def test_el_visor_de_guitarra_sin_datos_de_su_parte_muestra_el_estado_vacio(qtbot, window, tmp_path, monkeypatch):
    """Elegir el visor de guitarra con clics cuando la parte todavía no le llegó (sin afinación): no falla en cada
    cuadro, dibuja el estado vacío y, cuando llegan los datos, vuelve el diapasón."""
    make_strings_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    view = window.work_view
    monkeypatch.setattr(view.strings, "apply", lambda *arguments, **options: None)
    pick_part(qtbot, window, "other")
    choose_viewer(qtbot, window, "guitar", view.stage.shown_viewers()[0])
    canvas = view.stage.strings.canvases["guitar"]
    assert canvas.isVisible() and canvas.scene.tuning == ()
    empty = QuadBatch()
    assert canvas.paint_guarded(empty) and len(empty) > 0
    assert canvas.render_error == ""
    monkeypatch.undo()
    view._apply_family_viewers()
    assert canvas.scene.tuning
    board = QuadBatch()
    assert canvas.paint_guarded(board) and len(board) > len(empty)
