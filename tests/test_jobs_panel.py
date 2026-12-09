"""Panel de trabajos sin pantalla: los pasos de una obra en una columna, rehacer con confirmación, correr lo que
falta, filas desplegables con su log, la franja de otras obras y el avance en la biblioteca."""
import json
import os

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.errors import ErrorInfo
from zapada.works.work import WorkPaths


def escribir(path, texto="x", mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(texto)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


@pytest.fixture
def obra(tmp_path):
    paths = WorkPaths(tmp_path / "obra")
    escribir(paths.work_file, json.dumps({"title": "Nocturno", "source_url": "https://example.com/v"}), 1000)
    escribir(paths.video_dir / "original.mkv", "video", 1000)
    escribir(paths.audio_file, "wav", 1000)
    escribir(paths.notes_file("audio"), "notas", 2000)
    escribir(paths.midi_file("audio"), "MThd", 2000)
    return paths


@pytest.fixture
def panel(qtbot, tmp_path, monkeypatch):
    cola = JobQueue()
    monkeypatch.setattr(cola, "_schedule", lambda: None)
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    vista = JobsPanel(cola, PipelineRunner(cola, ajustes))
    qtbot.addWidget(vista)
    vista.task_requested.connect(lambda pedido: pedido.enqueue())
    vista.resize(900, 700)
    vista.show()
    return vista


def encolar_en_otra_obra(panel, raiz, titulo):
    """Un trabajo de otra obra, con el título que la cola recuerda para la franja."""
    return panel.queue.enqueue("Transcribe audio", ["transcribe-audio", str(raiz)], raiz, "transcribe-audio", None,
                               titulo)


def test_muestra_el_estado_de_cada_paso(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    filas = panel.pipeline_view.rows
    assert filas["fetch"].status.text().startswith("Done")
    assert filas["transcribe-audio"].action.text() == "Redo"
    assert filas["analyze"].action.text() == "Run"
    assert filas["score"].action.isEnabled()
    assert panel.pipeline_view.remaining_button.isVisible()
    assert "analy" in panel.pipeline_view.remaining_button.toolTip().lower()


def test_rehacer_pide_confirmacion_y_copia_antes(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    fila = panel.pipeline_view.rows["transcribe-audio"]
    fila.action.click()
    assert fila.confirm_box.isVisible()
    assert "audio.notes.json" in fila.confirm_text.text()
    assert "backups" in fila.confirm_text.text()
    assert panel.queue.jobs == []
    fila.keep_button.click()
    assert not fila.confirm_box.isVisible()
    assert panel.queue.jobs == []
    fila.action.click()
    fila.confirm_button.click()
    [job] = panel.queue.jobs
    assert job.stage == "transcribe-audio"
    assert job.arguments == ["transcribe-audio", str(obra.root)]
    assert job.work_title == "Nocturno"
    assert fila.action.text() == "Cancel"
    job.before_start(job)
    copias = list((obra.transcription_dir / "backups").iterdir())
    assert len(copias) == 1 and copias[0].name.endswith("-transcribe-audio")
    assert "backups" in job.log


def test_rehacer_fetch_avisa_que_el_video_no_se_copia(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    fila = panel.pipeline_view.rows["fetch"]
    fila.action.click()
    assert "original.mkv" in fila.confirm_text.text()
    assert "without a copy" in fila.confirm_text.text()
    fila.confirm_button.click()
    assert panel.queue.jobs[0].arguments[-1] == "--force"


def test_correr_lo_que_falta_encola_los_pasos_y_la_fila_muestra_el_avance(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    panel.pipeline_view.remaining_button.click()
    etapas = [job.stage for job in panel.queue.jobs]
    assert etapas == ["analyze", "score", "chords", "structure"]
    assert not panel.pipeline_view.remaining_button.isVisible()
    assert panel.pipeline_view.rows["score"].status.text() == "Queued"
    analisis = panel.queue.jobs[0]
    analisis.status, analisis.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(analisis, '@@zapada-progress {"event": "plan", "steps": [{"id": "cqt", "weight": 1}]}\n'
                         '@@zapada-progress {"event": "progress", "step": "cqt", "done": 40, "total": 100, '
                         '"unit": "blocks", "rate": 20.0, "remaining": 3.0}\n', is_final=False)
    fila = panel.pipeline_view.rows["analyze"]
    assert fila.action.text() == "Cancel"
    assert fila.track_box.isVisible()
    assert fila.status.text() == "Running 40%  ·  0:03 left"
    assert not panel.pipeline_view.rows["score"].track_box.isVisible()


def test_cada_paso_tiene_una_sola_linea_de_estado(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    filas = panel.pipeline_view.rows
    assert filas["transcribe-audio"].status.text().startswith("Done ")
    assert filas["analyze"].status.text() == "Not run"
    assert not filas["analyze"].track_box.isVisible()
    for fila in filas.values():
        assert "ipeline" not in fila.status.text() and "ipeline" not in fila.label.text()


def test_el_paso_hecho_dice_cuanto_tardo(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    job = panel.pipeline_view.runner.run_stage(obra.root, "transcribe-audio")
    panel.queue._finish(job, JobStatus.DONE, exit_code=0)
    job.started_at, job.finished_at = 100.0, 122.0
    panel.pipeline_view.refresh()
    assert panel.pipeline_view.rows["transcribe-audio"].status.text().endswith(" in 0:22")


def test_un_clic_en_la_fila_despliega_subpasos_y_log(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    job = panel.pipeline_view.runner.run_stage(obra.root, "analyze")
    job.status, job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(job, '@@zapada-progress {"event": "plan", "steps": [{"id": "cqt", "weight": 1}]}\n',
                         is_final=False)
    fila = panel.pipeline_view.rows["analyze"]
    assert not fila.is_expanded and not fila.detail_box.isVisible()
    QTest.mouseClick(fila.header_area, Qt.MouseButton.LeftButton, pos=fila.header_area.rect().center())
    assert fila.is_expanded and fila.detail_box.isVisible()
    assert fila.steps.rows and fila.log is not None
    assert fila.log.download_button.isVisible()
    QTest.mouseClick(fila.header_area, Qt.MouseButton.LeftButton, pos=fila.header_area.rect().center())
    assert not fila.is_expanded


def test_el_boton_de_la_fila_no_la_despliega(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    fila = panel.pipeline_view.rows["analyze"]
    QTest.mouseClick(fila.action, Qt.MouseButton.LeftButton)
    assert not fila.is_expanded
    assert panel.queue.jobs[0].stage == "analyze"


def test_una_fila_sin_corridas_lo_dice_al_desplegarla(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    fila = panel.pipeline_view.rows["analyze"]
    QTest.mouseClick(fila.chevron, Qt.MouseButton.LeftButton)
    assert fila.is_expanded and fila.no_run_label.isVisible() and fila.log is None


def test_paso_que_fallo_muestra_el_error_y_reintentar(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    job = panel.pipeline_view.runner.run_stage(obra.root, "analyze")
    job.status, job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(job, '@@zapada-progress {"event": "fail", "step": "cqt", "error": "sin memoria"}\n',
                         is_final=True)
    job.error = ErrorInfo(detail="sin memoria")
    panel.queue._finish(job, JobStatus.FAILED, exit_code=1)
    fila = panel.pipeline_view.rows["analyze"]
    assert fila.status.text().startswith("Failed: ") and "sin memoria" in fila.status.text()
    assert fila.action.text() == "Retry"
    panel.reveal_job(job, open_log=True)
    assert fila.is_expanded and fila.log.is_open


def test_descargar_el_log_lo_guarda_en_el_archivo_elegido(qtbot, panel, obra, tmp_path, monkeypatch):
    panel.set_work(obra.root, "Nocturno")
    job = panel.pipeline_view.runner.run_stage(obra.root, "analyze")
    panel.queue._consume(job, "linea uno\nlinea dos\n", is_final=False)
    destino = tmp_path / "analisis.log"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(destino), ""))
    fila = panel.pipeline_view.rows["analyze"]
    fila.set_expanded(True)
    # La lista de pasos ya no entra en el panel: el log desplegado toma su alto cuando se procesa el layout.
    qtbot.waitUntil(lambda: fila.log.download_button.height() > 0)
    QTest.mouseClick(fila.log.download_button, Qt.MouseButton.LeftButton)
    assert destino.read_text() == job.log and "linea dos" in job.log


def test_descargar_el_log_cancelado_no_escribe_nada(panel, obra, monkeypatch):
    panel.set_work(obra.root, "Nocturno")
    panel.pipeline_view.runner.run_stage(obra.root, "analyze")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: ("", ""))
    fila = panel.pipeline_view.rows["analyze"]
    fila.set_expanded(True)
    assert fila.log.download() is None


def test_completar_lo_que_falta_se_oculta_si_no_falta_nada(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    boton = panel.pipeline_view.remaining_button
    assert boton.isVisible() and boton.text() == "Complete missing steps"
    boton.click()
    assert not boton.isVisible()


def test_la_franja_lista_solo_lo_que_corre_o_espera_en_otras_obras(panel, obra, tmp_path):
    otra = tmp_path / "otra"
    otra.mkdir()
    panel.set_work(obra.root, "Nocturno")
    assert not panel.other_works.isVisible()
    panel.pipeline_view.runner.run_stage(obra.root, "analyze")
    assert not panel.other_works.isVisible()
    ajeno = encolar_en_otra_obra(panel, otra, "Vals")
    ajeno.status, ajeno.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(ajeno, '@@zapada-progress {"event": "plan", "steps": [{"id": "transcribe", "weight": 1}]}\n'
                         '@@zapada-progress {"event": "progress", "step": "transcribe", "done": 40, "total": 100, "unit": "blocks"}\n',
                         is_final=False)
    assert panel.other_works.isVisible()
    [boton] = panel.other_works.buttons.values()
    assert boton.text() == "Also running: Vals · Transcribe audio 40%"
    panel.queue._finish(ajeno, JobStatus.DONE, exit_code=0)
    assert not panel.other_works.isVisible()


def test_un_clic_en_la_franja_pasa_el_panel_a_esa_obra(panel, obra, tmp_path):
    otra = tmp_path / "otra"
    (otra / "Transcripcion").mkdir(parents=True)
    panel.set_work(obra.root, "Nocturno")
    encolar_en_otra_obra(panel, otra, "Vals")
    [boton] = panel.other_works.buttons.values()
    assert boton.text().startswith("Queued: Vals")
    QTest.mouseClick(boton, Qt.MouseButton.LeftButton)
    assert panel.pipeline_view.root == otra
    assert panel.pipeline_view.title_label.text() == "Vals"
    assert not panel.other_works.isVisible()
    panel.set_work(obra.root, "Nocturno")
    assert panel.other_works.isVisible()


def test_mostrar_el_progreso_de_la_importacion_solo_con_un_fetch_activo(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    pedidos = []
    panel.import_requested.connect(pedidos.append)
    assert not panel.pipeline_view.progress_button.isVisible()
    job = panel.pipeline_view.runner.run_stage(obra.root, "fetch", extra_arguments=("--force",))
    assert panel.pipeline_view.progress_button.isVisible()
    QTest.mouseClick(panel.pipeline_view.progress_button, Qt.MouseButton.LeftButton)
    assert pedidos == [job]


def test_la_biblioteca_repinta_solo_cuando_cambia_el_pixel(qtbot):
    from pathlib import Path

    from zapada.app.library.library_view import LibraryModel
    modelo = LibraryModel()
    cambios = []
    modelo.dataChanged.connect(lambda first, _last: cambios.append(first.row()))
    from zapada.works import library
    raiz = Path("/obras/a")
    modelo.set_entries([library.WorkEntry(raiz, "A", False, 10.0, "")])
    modelo.set_activity({raiz: 0.5})
    modelo.set_activity({raiz: 0.5001})
    assert cambios == [0]
    modelo.set_activity({})
    assert cambios == [0, 0]
    assert modelo.activity_fraction(raiz) == (False, None)


def test_no_hay_columna_de_actividad_y_los_pasos_ocupan_todo_el_ancho(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    QApplication.processEvents()
    assert not hasattr(panel, "activity") and not hasattr(panel, "splitter")
    assert panel.pipeline_view.width() > panel.width() * 0.9
