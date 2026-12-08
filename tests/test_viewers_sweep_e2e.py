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
    click_in_popup, english, open_part_menu, open_work_in_part, process_pool, window,
)
from test_string_viewers_e2e import choose_viewer, make_strings_work
from zapada.app.gpu import QuadBatch, RhiCanvas
from zapada.app.view_state import STRING_VIEWERS, VIEWERS

SAMPLE_TIMES = (0.0, 0.6, 1.2, 2.0, 4.0, 9.0)
REAL_WORK = Path(os.environ["ZAPADA_REAL_WORK"]) if os.environ.get("ZAPADA_REAL_WORK") else None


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
    open_work_in_part(qtbot, window, tmp_path / "obra")
    assert sweep(qtbot, window, caplog, STRING_VIEWERS) > 0


def test_todos_los_visores_en_cada_parte_dibujan_sin_errores(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "obra")
    open_work_in_part(qtbot, window, tmp_path / "obra")
    assert sweep(qtbot, window, caplog, VIEWERS) > 0


@pytest.mark.skipif(REAL_WORK is None or not REAL_WORK.is_dir(), reason="ZAPADA_REAL_WORK no apunta a la copia de una obra real")
def test_la_obra_real_dibuja_todos_los_visores_en_cada_parte(qtbot, window, tmp_path, caplog):
    root = shutil.copytree(REAL_WORK, tmp_path / "obra",
                           ignore=shutil.ignore_patterns("*.flac", "original.mkv", "audio.wav"))
    open_work_in_part(qtbot, window, root)
    assert sweep(qtbot, window, caplog, VIEWERS) > 0


def guitar_viewer_over_part(qtbot, window, track: str):
    """Elige la parte y después el visor de guitarra, con clics; devuelve su lienzo."""
    pick_part(qtbot, window, track)
    view = window.work_view
    choose_viewer(qtbot, window, "guitar", view.stage.shown_viewers()[0])
    canvas = view.stage.strings.canvases["guitar"]
    assert canvas.isVisible()
    return canvas


def painted_without_error(canvas, caplog, allowed: str = "No hay proxy") -> None:
    batch = QuadBatch()
    for _ in range(5):
        assert canvas.paint_guarded(batch)
    assert canvas.render_error == ""
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR
                and not record.getMessage().startswith(("No hay proxy", allowed))]


def test_la_guitarra_dice_cargando_mientras_se_leen_las_notas_de_su_parte(qtbot, window, tmp_path, monkeypatch, caplog):
    import threading

    from zapada.app import work_view as work_view_module

    make_strings_work(tmp_path / "obra")
    open_work_in_part(qtbot, window, tmp_path / "obra")
    release = threading.Event()
    real_loader = work_view_module.load_work_sources

    def slow_loader(requests):
        assert release.wait(20)
        return real_loader(requests)

    monkeypatch.setattr(work_view_module, "load_work_sources", slow_loader)
    canvas = guitar_viewer_over_part(qtbot, window, "guitar")
    assert window.work_view.sources_task.is_running
    assert canvas.scene.tuning
    assert canvas.status == "loading"
    assert [text for text, _style in canvas._status_lines()] == ["Loading notes..."]
    painted_without_error(canvas, caplog)
    release.set()
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    assert canvas.status == "" and len(canvas.scene.notes) > 0
    painted_without_error(canvas, caplog)


def test_la_guitarra_dice_que_no_se_pudo_cargar_si_la_lectura_falla(qtbot, window, tmp_path, monkeypatch, caplog):
    from zapada.app import work_view as work_view_module

    make_strings_work(tmp_path / "obra")
    open_work_in_part(qtbot, window, tmp_path / "obra")

    def failing_loader(requests):
        raise OSError("disco ausente")

    monkeypatch.setattr(work_view_module, "load_work_sources", failing_loader)
    canvas = guitar_viewer_over_part(qtbot, window, "guitar")
    qtbot.waitUntil(lambda: canvas.status == "failed", timeout=15000)
    assert [text for text, _style in canvas._status_lines()] == ["Could not load the notes."]
    painted_without_error(canvas, caplog, allowed="Falló en segundo plano")


def test_la_guitarra_solo_dice_que_la_parte_no_tiene_notas_si_de_verdad_no_tiene(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "obra")
    open_work_in_part(qtbot, window, tmp_path / "obra")
    canvas = guitar_viewer_over_part(qtbot, window, "other")
    assert canvas.status == "no-notes"
    assert canvas._status_lines()[0][0] == "This part has no guitar notes."
    painted_without_error(canvas, caplog)
