"""Diálogo de progreso de una importación sin procesos: los eventos de plan entran por JobQueue._consume, las
filas aparecen en orden, cada estado se ve y el pipeline se encola solo al terminar el fetch."""
import json

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMessageBox

from zapada.app.library.import_session import ImportSession, NewWorkRequest
from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus, StepStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_coordinator import TaskCoordinator
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.errors import ErrorInfo
from zapada.works.modes import MODE_PIANO_SOLO
from zapada.works.work import WorkPaths

PLAN = ["metadata", "download-video", "merge"]


def evento(**campos):
    return "@@zapada-progress " + json.dumps(campos) + "\n"


def plan(*pasos):
    return evento(event="plan", steps=[{"id": paso, "weight": 1} for paso in pasos])


@pytest.fixture
def ajustes(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def cola(monkeypatch):
    cola = JobQueue()
    monkeypatch.setattr(cola, "_schedule", lambda: None)
    return cola


@pytest.fixture
def obra(tmp_path):
    paths = WorkPaths(tmp_path / "obra")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Nocturno"}))
    return paths


def empezar(cola, trabajo):
    trabajo.status = JobStatus.RUNNING
    trabajo.started_at = cola.clock()


def terminar(cola, trabajo, estado=JobStatus.DONE):
    cola._finish(trabajo, estado, exit_code=0 if estado == JobStatus.DONE else 1)


@pytest.fixture
def importacion(qtbot, cola, ajustes, obra):
    runner = PipelineRunner(cola, ajustes)
    trabajo = cola.enqueue("Import: Nocturno", ["fetch", "https://example.com/v", str(obra.root)],
                           obra.root, "fetch", work_title="Nocturno")
    sesion = ImportSession(cola, runner, NewWorkRequest("https://example.com/v", "Nocturno", False, mode=MODE_PIANO_SOLO), "Nocturno",
                           obra.root, trabajo)
    dialogo = TaskProgressDialog(sesion)
    qtbot.addWidget(dialogo)
    dialogo.show()
    return dialogo


def textos(dialogo):
    return [fila.label.text() for fila in dialogo.step_rows]


def insignias(dialogo):
    return [fila.badge.text() for fila in dialogo.step_rows]


def test_las_filas_siguen_los_eventos_de_plan_y_no_una_lista_fija(importacion, cola):
    sesion = importacion.session
    assert textos(importacion)[0] == "Import"
    empezar(cola, sesion.fetch_job)
    cola._consume(sesion.fetch_job, plan("metadata", "otro-paso-nuevo", "merge"), is_final=False)
    assert textos(importacion)[:3] == ["Read the video information", "otro-paso-nuevo", "Merge video and audio"]
    assert textos(importacion)[3:] == ["Transcribe audio", "Analyze spectrogram", "Generate score"]
    assert insignias(importacion) == ["Pending"] * 6


def test_estados_de_cada_paso_en_orden(importacion, cola):
    trabajo = importacion.session.fetch_job
    empezar(cola, trabajo)
    cola._consume(trabajo, plan(*PLAN), is_final=False)
    cola._consume(trabajo, evento(event="start", step="metadata") + evento(event="done", step="metadata")
                  + evento(event="start", step="download-video")
                  + evento(event="progress", step="download-video", done=25, total=100, unit="bytes"), False)
    assert insignias(importacion)[:3] == ["OK", "25%", "Pending"]
    assert importacion.step_rows[0].row.status == StepStatus.DONE
    assert importacion.step_rows[1].row.status == StepStatus.RUNNING
    assert importacion.step_rows[1].detail.text() != ""
    assert importacion.background_button.isVisible()
    assert not importacion.close_button.isVisible()


def test_paso_sin_total_es_indeterminado(importacion, cola):
    trabajo = importacion.session.fetch_job
    empezar(cola, trabajo)
    cola._consume(trabajo, plan(*PLAN) + evento(event="start", step="metadata"), is_final=False)
    assert insignias(importacion)[0] == "Running"
    assert importacion.step_rows[0].track.target is None


def test_falla_muestra_el_error_y_reintentar_encola_de_nuevo(importacion, cola):
    trabajo = importacion.session.fetch_job
    empezar(cola, trabajo)
    cola._consume(trabajo, plan(*PLAN) + evento(event="start", step="metadata")
                  + evento(event="fail", step="metadata", error="sin red"), is_final=False)
    terminar(cola, trabajo, JobStatus.FAILED)
    fila = importacion.step_rows[0]
    assert insignias(importacion)[0] == "Failed"
    assert fila.error.text() == "sin red"
    assert not fila.error.isHidden()
    assert not fila.retry_button.isHidden()
    assert importacion.retry_button.isVisible()
    assert not importacion.final_button.isEnabled()
    assert insignias(importacion)[-2:] == ["Not run", "Not run"]
    assert "failed" in importacion.status_label.text().lower()
    fila.retry_button.click()
    nuevo = importacion.session.fetch_job
    assert nuevo is not trabajo and nuevo.status == JobStatus.QUEUED
    assert nuevo.arguments == trabajo.arguments
    assert importacion.session.jobs == [nuevo]
    assert insignias(importacion) == ["Pending"] * len(importacion.step_rows)


def test_falla_del_fetch_con_pasos_en_paralelo_cada_fila_roja_trae_su_error(importacion, cola):
    trabajo = importacion.session.fetch_job
    empezar(cola, trabajo)
    cola._consume(trabajo, evento(event="plan", steps=[
        {"id": "download-video", "weight": 1, "group": "download"},
        {"id": "download-audio", "weight": 1, "group": "download"},
        {"id": "merge", "weight": 1, "group": "prepare"}]), is_final=False)
    cola._consume(trabajo, evento(event="start", step="download-video") + evento(event="start", step="download-audio")
                  + evento(event="fail", step="download-audio", error="HTTP 404"), is_final=False)
    trabajo.error = ErrorInfo(detail="HTTP 404")
    terminar(cola, trabajo, JobStatus.FAILED)
    filas = importacion.session.rows()
    rojas = [fila for fila in filas if fila.status == StepStatus.FAILED]
    assert rojas and all(fila.error for fila in rojas)
    assert [fila.error for fila in rojas] == [ErrorInfo(detail="HTTP 404")]
    assert [fila.status for fila in filas[1:]] == [StepStatus.CANCELLED] * (len(filas) - 1)
    assert not importacion.step_rows[0].error.isHidden()


def test_reintentar_un_paso_del_pipeline_solo_reencola_ese_y_lo_que_dependia(importacion, cola, obra):
    sesion = importacion.session
    terminar(cola, sesion.fetch_job)
    sesion.start_pipeline(obra.root)
    audio, analisis, _partitura = sesion.jobs[1:]
    terminar(cola, audio, JobStatus.FAILED)
    importacion.retry_failed()
    assert [trabajo.stage for trabajo in sesion.jobs[1:]] == ["transcribe-audio", "score", "analyze"]
    assert audio not in sesion.jobs and sesion.jobs[3] is analisis
    assert sesion.jobs[1].status == JobStatus.QUEUED
    assert sesion.failed_row() is None


def test_abrir_obra_queda_habilitado_al_final_y_emite_la_ruta(importacion, cola, obra, qtbot):
    sesion = importacion.session
    terminar(cola, sesion.fetch_job)
    sesion.start_pipeline(obra.root)
    assert importacion.final_button.isEnabled()
    assert importacion.final_button.text() == "Open work"
    assert not importacion.final_button.property("variant")
    for trabajo in sesion.jobs[1:]:
        terminar(cola, trabajo)
    assert not importacion.background_button.isVisible()
    assert importacion.close_button.isVisible()
    assert importacion.final_button.property("variant") == "primary"
    assert importacion.status_label.text().startswith("Ready")
    abiertas = []
    sesion.on_finish = lambda: abiertas.append(sesion.root)
    importacion.final_button.click()
    assert abiertas == [obra.root]
    assert not importacion.isVisible()


def test_correr_en_segundo_plano_cierra_el_dialogo_y_los_trabajos_siguen(importacion, cola):
    sesion = importacion.session
    empezar(cola, sesion.fetch_job)
    importacion.background_button.click()
    assert not importacion.isVisible()
    assert sesion.fetch_job.status == JobStatus.RUNNING
    assert sesion.is_active
    cola._consume(sesion.fetch_job, plan(*PLAN), is_final=False)
    importacion.show()
    assert len(importacion.step_rows) == len(PLAN) + 3


def test_el_dialogo_se_puede_reabrir_y_muestra_lo_avanzado(importacion, cola):
    trabajo = importacion.session.fetch_job
    empezar(cola, trabajo)
    cola._consume(trabajo, plan(*PLAN) + evento(event="start", step="metadata")
                  + evento(event="done", step="metadata"), is_final=False)
    importacion.close()
    importacion.show()
    assert insignias(importacion)[0] == "OK"
    assert importacion.summary.text().startswith("Nocturno  ·  1 of 6 steps")


@pytest.fixture
def ventana(qtbot, tmp_path, monkeypatch, obra):
    ajustes = AppSettings(QSettings(str(tmp_path / "ventana.ini"), QSettings.Format.IniFormat))
    ventana = MainWindow(ajustes)
    qtbot.addWidget(ventana)
    monkeypatch.setattr(ventana.queue, "_schedule", lambda: None)
    monkeypatch.setattr(TaskCoordinator, "_target_folder", staticmethod(lambda request: obra.root))
    monkeypatch.setattr(QMessageBox, "question", lambda *argumentos, **opciones: QMessageBox.StandardButton.Yes)
    return ventana


def importar_y_terminar_el_fetch(ventana):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    assert sesion.pending_stages
    assert ventana.tasks.dialogs[sesion].isVisible()
    terminar(ventana.queue, sesion.fetch_job)
    return sesion


def test_el_pipeline_se_encola_solo_al_terminar_el_fetch(ventana):
    sesion = importar_y_terminar_el_fetch(ventana)
    assert [trabajo.stage for trabajo in sesion.jobs] == ["fetch", "transcribe-audio", "analyze", "score"]
    grupo = ventana.queue.group_of(sesion.jobs[1])
    assert grupo is not None and grupo.label == "Import work"
    assert sesion.pending_stages == []


def test_si_el_fetch_falla_el_pipeline_no_se_encola(ventana):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    terminar(ventana.queue, sesion.fetch_job, JobStatus.FAILED)
    assert [trabajo.stage for trabajo in sesion.jobs] == ["fetch"]
    assert sesion.is_blocked and not sesion.is_active


def test_reabrir_el_dialogo_desde_la_tarjeta_de_la_biblioteca(ventana, obra):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    dialogo = ventana.tasks.dialogs[sesion]
    dialogo.close()
    assert not dialogo.isVisible()
    ventana.library_view.import_requested.emit(obra.root)
    assert dialogo.isVisible()


def test_el_boton_del_panel_de_trabajos_reabre_el_dialogo(ventana):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    dialogo = ventana.tasks.dialogs[sesion]
    dialogo.close()
    ventana.jobs_panel.set_work(sesion.root, "Nocturno")
    boton = ventana.jobs_panel.pipeline_view.progress_button
    assert not boton.isHidden()
    boton.click()
    assert dialogo.isVisible()


def anunciar_audio(ventana, trabajo):
    ventana.queue.job_milestone.emit(trabajo, "audio")


def test_con_el_audio_listo_arrancan_solo_los_pasos_que_lo_necesitan(ventana):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    empezar(ventana.queue, sesion.fetch_job)
    anunciar_audio(ventana, sesion.fetch_job)
    assert [trabajo.stage for trabajo in sesion.jobs] == ["fetch", "transcribe-audio", "analyze"]
    assert sesion.pending_stages == ["score"]
    terminar(ventana.queue, sesion.fetch_job)
    assert [trabajo.stage for trabajo in sesion.jobs] == ["fetch", "transcribe-audio", "analyze", "score"]


def test_otro_hito_o_un_aviso_repetido_no_encola_de_mas(ventana):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, False, mode=MODE_PIANO_SOLO))
    ventana.queue.job_milestone.emit(sesion.fetch_job, "otro")
    assert len(sesion.jobs) == 1
    anunciar_audio(ventana, sesion.fetch_job)
    anunciar_audio(ventana, sesion.fetch_job)
    assert [trabajo.stage for trabajo in sesion.jobs] == ["fetch", "transcribe-audio", "analyze"]


def test_el_proyecto_sin_nombre_se_crea_cuando_no_queda_ningun_trabajo_de_la_importacion(ventana, monkeypatch, obra):
    destino = obra.root.parent / "proyecto"
    movidas = []
    monkeypatch.setattr(TaskCoordinator, "_promote_to_project", lambda self, origen: movidas.append(origen) or destino)
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "", False, False, mode=MODE_PIANO_SOLO))
    assert sesion.is_promotion_pending
    empezar(ventana.queue, sesion.fetch_job)
    anunciar_audio(ventana, sesion.fetch_job)
    terminar(ventana.queue, sesion.fetch_job)
    assert movidas == [] and not sesion.can_finish
    for trabajo in sesion.jobs[1:-1]:
        terminar(ventana.queue, trabajo)
    assert movidas == []
    terminar(ventana.queue, sesion.jobs[-1])
    assert movidas == [obra.root] and sesion.root == destino
    assert not sesion.is_promotion_pending and sesion.can_finish


def test_con_nombre_no_hay_promocion_pendiente(ventana):
    sesion = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", False, False, mode=MODE_PIANO_SOLO))
    assert not sesion.is_promotion_pending
    terminar(ventana.queue, sesion.fetch_job)
    assert sesion.can_finish


def test_forget_root_drops_the_sessions_and_dialogs_of_that_work(ventana, obra):
    session = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    assert session in ventana.tasks.sessions
    ventana.tasks.forget_root(obra.root)
    assert ventana.tasks.sessions == []
    assert session not in ventana.tasks.dialogs


def test_a_failed_import_stays_so_its_error_can_be_reopened(ventana):
    session = ventana.tasks.start_import(NewWorkRequest("https://example.com/v", "Nocturno", True, mode=MODE_PIANO_SOLO))
    terminar(ventana.queue, session.fetch_job, JobStatus.FAILED)
    ventana.tasks.dialogs[session].close()
    assert session in ventana.tasks.dialogs


def test_in_the_library_only_the_global_actions_are_enabled(ventana):
    from zapada.app.shortcuts import SHORTCUTS_BY_ID

    ventana.show_library()
    for action_id, action in ventana.actions_by_id.items():
        spec = SHORTCUTS_BY_ID.get(action_id)
        if spec is not None and not spec.is_global:
            assert not action.isEnabled(), action_id
