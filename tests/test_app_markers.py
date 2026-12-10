"""Persistencia de marcadores: escritura atómica, contrato de markers.json y recarga externa."""
import json
import os
import time

import pytest

from zapada.app.work.markers_store import MarkersDocument
from zapada.works.markers import MarkersError, read_markers_file


def test_guardar_respeta_el_contrato(qtbot, tmp_path):
    ruta = tmp_path / "Transcripcion" / "markers.json"
    documento = MarkersDocument(ruta)
    documento.add_marker(12.48, "Tema A")
    documento.add_marker(3.0)
    documento.add_loop(12.48, 31.2, "Intro")
    contenido = json.loads(ruta.read_text(encoding="utf-8"))
    assert contenido["version"] == 1 and contenido["updated"]
    assert [m["time"] for m in contenido["markers"]] == [3.0, 12.48]
    assert contenido["loops"][0] == {**contenido["loops"][0], "start": 12.48, "end": 31.2, "label": "Intro"}
    assert not list(ruta.parent.glob("*.tmp"))


def test_recarga_cuando_otro_proceso_reescribe_por_rename(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    documento = MarkersDocument(ruta)
    documento.add_marker(1.0, "propio")
    cambios = []
    documento.changed.connect(lambda: cambios.append(1))
    externo = {"version": 1, "updated": "2026-11-26T02:10:00.123-03:00",
               "markers": [{"id": "m-1", "time": 9.5, "label": "externo"}], "loops": []}
    temporal = tmp_path / "markers.json.ext"
    temporal.write_text(json.dumps(externo), encoding="utf-8")
    time.sleep(0.01)
    os.replace(temporal, ruta)
    qtbot.waitUntil(lambda: documento.data.markers and documento.data.markers[0].label == "externo", timeout=4000)
    assert cambios
    documento.add_marker(20.0, "despues")
    assert [m.label for m in read_markers_file(ruta).markers] == ["externo", "despues"]


def test_escritura_propia_no_dispara_recarga(qtbot, tmp_path):
    documento = MarkersDocument(tmp_path / "markers.json")
    documento.add_marker(1.0)
    assert documento.reload_if_modified() is False


def test_version_desconocida_se_informa(qtbot, tmp_path):
    ruta = tmp_path / "markers.json"
    ruta.write_text(json.dumps({"version": 9}))
    with pytest.raises(MarkersError):
        read_markers_file(ruta)
    documento = MarkersDocument(ruta)
    errores = []
    documento.error_occurred.connect(errores.append)
    ruta.write_text(json.dumps({"version": 7}))
    os.utime(ruta, (time.time() + 5, time.time() + 5))
    documento.reload_if_modified()
    assert errores


def test_navegacion_entre_marcadores(qtbot, tmp_path):
    documento = MarkersDocument(tmp_path / "markers.json")
    for segundos in (5.0, 10.0, 20.0):
        documento.add_marker(segundos)
    assert documento.previous_marker_time(10.0) == 5.0
    assert documento.next_marker_time(10.0) == 20.0
    assert documento.next_marker_time(20.0) is None


@pytest.mark.parametrize("content", ["[]", "3", json.dumps({"version": 1, "markers": [3]})])
def test_a_markers_file_of_the_wrong_shape_is_markers_unreadable(tmp_path, content):
    path = tmp_path / "markers.json"
    path.write_text(content)
    with pytest.raises(MarkersError) as caught:
        read_markers_file(path)
    assert caught.value.info.code == "markers-unreadable"
