"""Compases marcados a mano (downbeats): almacén, atajos, línea de tiempo y cierre del reproductor."""
import json
import logging

import pytest
from PySide6.QtWidgets import QMessageBox

from zapada.app.i18n import install_language
from zapada.app.player.timeline import TimelineWidget
from zapada.app.shortcuts import SHORTCUTS
from zapada.app.work.markers_store import MarkersDocument
from zapada.app.work.panels import MarkersPanel
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.markers import read_markers_file


@pytest.fixture(autouse=True)
def ajustes_aislados(tmp_path):
    """Las preferencias (QSettings) van a una carpeta temporal, nunca a ~/.config."""
    from PySide6.QtCore import QSettings
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


@pytest.fixture
def espanol(qapp):
    """La interfaz en español (la app arranca en inglés); se restaura al terminar."""
    assert install_language("es")
    yield
    install_language("en")


def test_agregar_ordena_y_guarda(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    documento = MarkersDocument(ruta)
    documento.add_downbeat(12.48)
    documento.add_downbeat(3.0)
    contenido = json.loads(ruta.read_text(encoding="utf-8"))
    assert [d["time"] for d in contenido["downbeats"]] == [3.0, 12.48]
    assert all(d["id"].startswith("d-") for d in contenido["downbeats"])


def test_deshacer_quita_el_ultimo_tocado_no_el_mayor(qtbot, tmp_path):
    documento = MarkersDocument(tmp_path / "markers.json")
    documento.add_downbeat(30.0)
    segundo = documento.add_downbeat(10.0)
    assert documento.undo_downbeat() == segundo
    assert [d.time for d in documento.data.downbeats] == [30.0]
    documento.undo_downbeat()
    assert documento.undo_downbeat() is None


def test_borrar_todos(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    documento = MarkersDocument(ruta)
    documento.add_downbeat(1.0)
    documento.add_downbeat(2.0)
    documento.clear_downbeats()
    assert read_markers_file(ruta).downbeats == []


def test_conserva_marcadores_y_loops(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    documento = MarkersDocument(ruta)
    documento.add_marker(5.0, "A")
    documento.add_loop(1.0, 2.0, "L")
    documento.add_downbeat(4.0)
    documento.undo_downbeat()
    leido = read_markers_file(ruta)
    assert [m.label for m in leido.markers] == ["A"] and [l.label for l in leido.loops] == ["L"]
    assert not list(tmp_path.glob("*.tmp"))


def test_archivo_viejo_sin_el_campo_es_valido(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    ruta.write_text(json.dumps({"version": 1, "markers": [{"id": "m-1", "time": 2.0}], "loops": []}))
    documento = MarkersDocument(ruta)
    assert documento.data.downbeats == [] and len(documento.data.markers) == 1
    documento.add_downbeat(1.5)
    assert len(read_markers_file(ruta).downbeats) == 1


def test_lee_downbeats_desordenados_y_ordena(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    ruta.write_text(json.dumps({"version": 1, "markers": [], "loops": [],
                                "downbeats": [{"id": "d-2", "time": 9.0}, {"id": "d-1", "time": 1.0}]}))
    assert [d.time for d in read_markers_file(ruta).downbeats] == [1.0, 9.0]


def test_panel_cuenta_y_pide_confirmacion(qtbot, tmp_path, monkeypatch, espanol):
    documento = MarkersDocument(tmp_path / "markers.json")
    panel = MarkersPanel()
    qtbot.addWidget(panel)
    panel.set_document(documento)
    assert panel.downbeat_label.text() == "0 compases marcados"
    documento.add_downbeat(1.0)
    assert panel.downbeat_label.text() == "1 compás marcado"
    documento.add_downbeat(2.0)
    assert panel.downbeat_label.text() == "2 compases marcados"
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    panel.clear_downbeats()
    assert len(documento.data.downbeats) == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    panel.clear_downbeats()
    assert documento.data.downbeats == []


def test_linea_de_tiempo_dibuja_los_compases(qtbot, tmp_path):
    documento = MarkersDocument(tmp_path / "markers.json")
    documento.add_downbeat(10.0)
    reloj = PlaybackClock()
    reloj.duration = 100.0
    linea = TimelineWidget(reloj)
    qtbot.addWidget(linea)
    linea.resize(400, 64)
    linea.set_markers(documento.data)
    assert [d.time for d in linea.markers.downbeats] == [10.0]
    imagen = linea.grab().toImage()
    assert imagen.width() == round(400 * imagen.devicePixelRatio())


def test_atajos_de_compases_estan_en_la_tabla():
    teclas = {spec.action_id: spec.keys for spec in SHORTCUTS}
    assert teclas["add_downbeat"] == ("B",) and teclas["undo_downbeat"] == ("Shift+B",)


def test_atajo_b_agrega_un_compas_en_la_ventana(qtbot, tmp_path, monkeypatch):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    vista = WorkView(JobQueue())
    qtbot.addWidget(vista)
    vista.markers = MarkersDocument(tmp_path / "markers.json", vista)
    vista.markers.changed.connect(vista._on_markers_changed)
    vista.markers_panel.set_document(vista.markers)
    vista.controller.clock.duration = 100.0
    vista.controller.clock.jump(12.5)
    vista.callbacks()["add_downbeat"]()
    assert [d.time for d in vista.timeline.markers.downbeats] == [12.5]
    vista.callbacks()["undo_downbeat"]()
    assert vista.timeline.markers.downbeats == []
    vista.controller.shutdown()


def test_cerrar_dos_veces_no_pausa_mpv_terminado(qtbot, caplog):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    vista = WorkView(JobQueue())
    qtbot.addWidget(vista)
    with caplog.at_level(logging.ERROR):
        vista.shutdown()
        vista.shutdown()
        vista.controller.pause()
    assert vista.controller.is_terminated
    assert not [r for r in caplog.records if "falló" in r.getMessage()]
