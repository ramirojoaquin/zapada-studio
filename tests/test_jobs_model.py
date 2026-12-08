"""Modelo de trabajos de la app: eventos del protocolo, fracción general, tiempo restante, lectura de la salida
del proceso y cancelación de lo que dependía de un paso que falló."""
import json

import pytest

from zapada.app.tasks.jobs import (
    Job,
    JobQueue,
    JobRequest,
    JobStatus,
    StepStatus,
    apply_event,
    dependent_stages,
    settle_steps,
)
from zapada.errors import NO_ERROR, ErrorInfo
from zapada.progress import PREFIX
from zapada.runtime.resource_budget import DEFAULT_MANUAL_CPU_JOBS


def evento(**campos) -> dict:
    return campos


def plan(job: Job, *pasos: tuple[str, float]) -> None:
    apply_event(job, evento(event="plan", steps=[{"id": paso, "weight": peso} for paso, peso in pasos]), 0.0)


def test_transiciones_de_un_paso_y_fraccion_pesada():
    job = Job(1, "Importar", ["fetch"], status=JobStatus.RUNNING)
    plan(job, ("metadata", 1), ("download-video", 3))
    assert job.overall_fraction() == 0.0
    apply_event(job, evento(event="start", step="metadata"), 1.0)
    assert job.step("metadata").status == StepStatus.RUNNING
    assert job.step("metadata").fraction is None
    apply_event(job, evento(event="done", step="metadata"), 2.0)
    assert job.overall_fraction() == pytest.approx(0.25)
    apply_event(job, evento(event="progress", step="download-video", done=50, total=100, unit="bytes",
                            rate=10.0, remaining=5.0), 3.0)
    assert job.step("download-video").status == StepStatus.RUNNING
    assert job.current_step.id == "download-video"
    assert job.overall_fraction() == pytest.approx(0.25 + 0.75 * 0.5)
    apply_event(job, evento(event="done", step="download-video"), 4.0)
    assert job.step("download-video").done == 100
    assert job.step("download-video").duration(9.0) == pytest.approx(1.0)
    assert job.overall_fraction() == pytest.approx(1.0)


def test_paso_indeterminado_cuenta_cero_y_salteado_entero():
    job = Job(1, "Partitura", ["score"], status=JobStatus.RUNNING)
    plan(job, ("tempo-map", 1), ("engrave", 1))
    apply_event(job, evento(event="skip", step="tempo-map"), 1.0)
    apply_event(job, evento(event="start", step="engrave"), 1.0)
    assert job.step("tempo-map").status == StepStatus.SKIPPED
    assert job.overall_fraction() == pytest.approx(0.5)


def test_falla_y_lo_que_quedaba_corriendo():
    job = Job(1, "Video", ["analyze"], status=JobStatus.RUNNING)
    plan(job, ("scan", 1), ("write-midi", 1))
    apply_event(job, evento(event="start", step="scan"), 1.0)
    apply_event(job, evento(event="fail", step="write-midi", error="disco lleno"), 2.0)
    assert job.failed_step.id == "write-midi"
    assert job.failed_step.error == ErrorInfo(detail="disco lleno")
    job.status = JobStatus.FAILED
    settle_steps(job, 3.0)
    assert job.step("scan").status == StepStatus.CANCELLED
    assert job.step("scan").error == NO_ERROR
    cancelado = Job(2, "Video", ["analyze"], status=JobStatus.CANCELLED)
    plan(cancelado, ("scan", 1))
    apply_event(cancelado, evento(event="start", step="scan"), 1.0)
    settle_steps(cancelado, 2.0)
    assert cancelado.step("scan").status == StepStatus.CANCELLED


def test_un_paso_fuera_del_plan_se_agrega_al_final():
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    plan(job, ("a", 1))
    apply_event(job, evento(event="start", step="b"), 1.0)
    assert [step.id for step in job.steps] == ["a", "b"]


def test_sin_plan_no_hay_fraccion_salvo_terminado():
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    assert job.overall_fraction() is None
    job.status = JobStatus.DONE
    assert job.overall_fraction() == 1.0


def test_restante_del_cli_en_el_ultimo_paso_y_pendiente_si_quedan_mas():
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    plan(job, ("a", 1), ("b", 1))
    for segundo in range(0, 11):
        apply_event(job, evento(event="progress", step="a", done=segundo, total=10, unit="seconds",
                                rate=1.0, remaining=10 - segundo), float(segundo))
    # Falta b: el restante sale de la pendiente de la barra general (5 % por segundo, queda el 50 %).
    assert job.remaining(10.0) == pytest.approx(10.0)
    apply_event(job, evento(event="done", step="a"), 10.0)
    apply_event(job, evento(event="progress", step="b", done=2, total=10, unit="seconds", rate=1.0,
                            remaining=8.0), 12.0)
    # Solo queda b: vale lo que informó el CLI menos lo que pasó desde el informe.
    assert job.remaining(15.0) == pytest.approx(5.0)
    job.status = JobStatus.DONE
    assert job.remaining(15.0) is None


def test_dependencias_transitivas():
    # score se arma con las notas de la transcripción (requires_any): si esta falla, score no corre.
    assert dependent_stages("transcribe-audio") == {"score"}
    assert dependent_stages("analyze") == set()
    assert dependent_stages("fetch") >= {"transcribe-audio", "analyze", "import-score", "score"}


def linea(**campos) -> str:
    return PREFIX + json.dumps(campos)


def test_lectura_de_la_salida_separa_progreso_del_log(qapp):
    tiempo = [100.0]
    cola = JobQueue(clock=lambda: tiempo[0])
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    cambios, logs = [], []
    cola.job_changed.connect(cambios.append)
    cola.log_appended.connect(lambda _job, texto: logs.append(texto))
    plan_linea = linea(event="plan", steps=[{"id": "a", "weight": 1}])
    cola._consume(job, plan_linea[:20], is_final=False)
    assert job.steps == [] and cambios == []
    cola._consume(job, plan_linea[20:] + "\nhola\r\n" + linea(event="start", step="a") + "\n50%\r60%", False)
    assert [step.id for step in job.steps] == ["a"]
    assert job.step("a").status == StepStatus.RUNNING
    assert logs == ["hola\n50%\n"]
    assert PREFIX not in job.log
    cola._consume(job, "", is_final=True)
    assert logs[-1] == "60%\n"
    cola._consume(job, PREFIX + "{roto\n", is_final=False)
    assert "{roto" in job.log


def test_si_falla_un_paso_se_cancela_lo_que_lo_necesitaba(qapp, tmp_path, monkeypatch):
    cola = JobQueue()
    monkeypatch.setattr(cola, "_schedule", lambda: None)
    pedidos = [JobRequest(paso, [paso, str(tmp_path)], paso) for paso in
               ("fetch", "transcribe-audio", "analyze", "score")]
    grupo = cola.enqueue_group("Lo que falta", tmp_path, pedidos)
    fetch = grupo.jobs[0]
    fetch.status = JobStatus.RUNNING
    cola._finish(fetch, JobStatus.FAILED, exit_code=1)
    estados = {job.stage: job.status for job in grupo.jobs}
    assert estados == {"fetch": JobStatus.FAILED, "transcribe-audio": JobStatus.CANCELLED,
                       "analyze": JobStatus.CANCELLED, "score": JobStatus.CANCELLED}
    assert grupo.jobs[1].error
    assert grupo.status == JobStatus.FAILED
    assert 0.0 <= grupo.overall_fraction() < 1.0


def test_si_falla_la_transcripcion_la_partitura_encolada_no_corre(cola_sin_procesos, tmp_path):
    pedidos = [JobRequest(paso, [paso, str(tmp_path)], paso) for paso in ("transcribe-audio", "analyze", "score")]
    transcripcion, analisis, partitura = cola_sin_procesos.enqueue_group("Importar", tmp_path, pedidos).jobs
    cola_sin_procesos._finish(transcripcion, JobStatus.FAILED, 1)
    assert partitura.status == JobStatus.CANCELLED
    assert partitura.error == ErrorInfo("step-not-run")
    assert analisis.status == JobStatus.RUNNING


def test_respaldo_que_falla_hace_fallar_el_trabajo_sin_correrlo(qapp, tmp_path):
    cola = JobQueue()
    terminados = []
    cola.job_finished.connect(terminados.append)

    def falla(_job):
        raise OSError("sin permiso")

    job = cola.enqueue("Rehacer", ["analyze", str(tmp_path)], tmp_path, "analyze", falla)
    assert job.status == JobStatus.FAILED
    assert job.error == ErrorInfo("backup-failed", detail="sin permiso")
    assert terminados == [job]


# --- Planificador: recursos, dependencias e hito del audio ---------------------------------------------------------

@pytest.fixture
def cola_sin_procesos(qapp, monkeypatch):
    """Una cola cuyo arranque solo marca el trabajo como corriendo: se prueba qué decide arrancar, no los procesos."""
    cola = JobQueue()
    monkeypatch.setattr(cola, "_start", lambda job: setattr(job, "status", JobStatus.RUNNING))
    return cola


def encolar(cola, raiz, etapa):
    return cola.enqueue(etapa, [etapa, str(raiz)], raiz, etapa)


def estados(*jobs):
    return [job.status for job in jobs]


def test_la_gpu_corre_de_a_un_trabajo_y_la_cpu_en_paralelo(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    primero = encolar(cola, tmp_path / "a", "transcribe-audio")
    segundo = encolar(cola, tmp_path / "b", "transcribe-audio")
    analisis = encolar(cola, tmp_path / "b", "analyze")
    assert estados(primero, segundo, analisis) == [JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.RUNNING]
    cola._finish(primero, JobStatus.DONE, 0)
    assert segundo.status == JobStatus.RUNNING


def test_la_cpu_tiene_un_tope_de_trabajos_a_la_vez(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    jobs = [encolar(cola, tmp_path / str(numero), "analyze") for numero in range(DEFAULT_MANUAL_CPU_JOBS + 2)]
    assert [job.status for job in jobs].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS
    cola._finish(jobs[0], JobStatus.DONE, 0)
    assert [job.status for job in jobs].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS


def test_un_paso_espera_a_su_prerrequisito_y_al_mismo_paso_de_su_obra(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    fetch = encolar(cola, tmp_path, "fetch")
    video = encolar(cola, tmp_path, "import-score")
    otra_obra = encolar(cola, tmp_path / "otra", "import-score")
    repetido = encolar(cola, tmp_path / "otra", "import-score")
    assert estados(fetch, video, otra_obra, repetido) == [
        JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.QUEUED]
    cola._finish(fetch, JobStatus.DONE, 0)
    assert video.status == JobStatus.RUNNING


def test_con_el_audio_listo_el_audio_arranca_sin_esperar_al_resto_del_fetch(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    fetch = encolar(cola, tmp_path, "fetch")
    transcripcion = encolar(cola, tmp_path, "transcribe-audio")
    analisis = encolar(cola, tmp_path, "analyze")
    video = encolar(cola, tmp_path, "import-score")
    assert estados(transcripcion, analisis) == [JobStatus.QUEUED, JobStatus.QUEUED]
    hitos = []
    cola.job_milestone.connect(lambda job, hito: hitos.append((job.stage, hito)))
    cola._consume(fetch, PREFIX + json.dumps({"event": "ready", "milestone": "audio"}) + "\n", is_final=False)
    assert hitos == [("fetch", "audio")] and fetch.milestones == ["audio"]
    assert estados(transcripcion, analisis, video) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED]
    cola._finish(fetch, JobStatus.DONE, 0)
    assert video.status == JobStatus.RUNNING


def test_si_el_fetch_falla_despues_del_audio_el_analisis_encolado_sigue(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    pedidos = [JobRequest(etapa, [etapa, str(tmp_path)], etapa) for etapa in ("fetch", "analyze", "import-score")]
    fetch, analisis, video = cola.enqueue_group("Importar", tmp_path, pedidos).jobs
    fetch.milestones.append("audio")
    cola._finish(fetch, JobStatus.FAILED, 1)
    assert analisis.status == JobStatus.RUNNING
    assert video.status == JobStatus.CANCELLED


def test_cancelar_un_trabajo_en_marcha_no_toca_a_los_que_corren_a_la_vez(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    analisis = encolar(cola, tmp_path / "a", "analyze")
    otro = encolar(cola, tmp_path / "b", "analyze")
    cola._finish(analisis, JobStatus.CANCELLED, 0)
    assert estados(analisis, otro) == [JobStatus.CANCELLED, JobStatus.RUNNING]


def test_si_el_proceso_muere_sin_marcar_un_paso_ese_paso_falla_con_el_error_del_trabajo():
    job = Job(1, "Video", ["fetch"], status=JobStatus.RUNNING)
    plan(job, ("download-video", 1), ("download-audio", 1))
    apply_event(job, evento(event="start", step="download-video"), 1.0)
    apply_event(job, evento(event="start", step="download-audio"), 1.0)
    job.status, job.error = JobStatus.FAILED, "Killed"
    settle_steps(job, 2.0)
    failed = [step for step in job.steps if step.status == StepStatus.FAILED]
    assert [(step.id, step.error) for step in failed] == [("download-video", "Killed")]
    assert job.step("download-audio").status == StepStatus.CANCELLED


def test_un_paso_que_corria_junto_a_uno_que_fallo_queda_cancelado_y_el_que_fallo_conserva_su_error():
    job = Job(1, "Video", ["fetch"], status=JobStatus.RUNNING)
    plan(job, ("download-video", 1), ("download-audio", 1))
    apply_event(job, evento(event="start", step="download-video"), 1.0)
    apply_event(job, evento(event="start", step="download-audio"), 1.0)
    apply_event(job, evento(event="fail", step="download-audio", error="HTTP 404"), 2.0)
    job.status = JobStatus.FAILED
    settle_steps(job, 3.0)
    assert job.failed_step.id == "download-audio" and job.failed_step.error == ErrorInfo(detail="HTTP 404")
    assert job.step("download-video").status == StepStatus.CANCELLED


# --- Transcripción en CPU ------------------------------------------------------------------------------------------

def cola_con_arranque_simulado(monkeypatch, has_gpu: bool) -> JobQueue:
    """Una cola cuyo arranque marca el trabajo como corriendo y decide, como el real, si es una transcripción en CPU."""
    cola = JobQueue(has_gpu=lambda: has_gpu)

    def arrancar(job):
        job.status = JobStatus.RUNNING
        job.is_cpu_transcription = cola._is_cpu_transcription(job, cola.device_preference())

    monkeypatch.setattr(cola, "_start", arrancar)
    return cola


def test_dos_transcripciones_en_cpu_nunca_corren_juntas(qapp, monkeypatch, tmp_path):
    cola = cola_con_arranque_simulado(monkeypatch, has_gpu=False)
    primera = encolar(cola, tmp_path / "a", "transcribe-audio")
    segunda = encolar(cola, tmp_path / "b", "transcribe-audio")
    assert primera.is_cpu_transcription
    assert estados(primera, segunda) == [JobStatus.RUNNING, JobStatus.QUEUED]
    cola._finish(primera, JobStatus.DONE, 0)
    assert segunda.status == JobStatus.RUNNING


def test_con_una_transcripcion_en_cpu_el_resto_de_la_cpu_baja_a_un_solo_paso(qapp, monkeypatch, tmp_path):
    cola = cola_con_arranque_simulado(monkeypatch, has_gpu=False)
    transcripcion = encolar(cola, tmp_path / "a", "transcribe-audio")
    pasos = [encolar(cola, tmp_path / str(numero), "analyze") for numero in range(3)]
    assert estados(transcripcion, *pasos) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.QUEUED]
    cola._finish(transcripcion, JobStatus.DONE, 0)
    assert [job.status for job in pasos].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS


def test_en_gpu_la_transcripcion_no_limita_a_la_cpu(qapp, monkeypatch, tmp_path):
    cola = cola_con_arranque_simulado(monkeypatch, has_gpu=True)
    transcripcion = encolar(cola, tmp_path / "a", "transcribe-audio")
    pasos = [encolar(cola, tmp_path / str(numero), "analyze") for numero in range(DEFAULT_MANUAL_CPU_JOBS)]
    assert not transcripcion.is_cpu_transcription
    assert [job.status for job in pasos].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS


def test_solo_cpu_vale_aunque_haya_gpu(qapp):
    cola = JobQueue(has_gpu=lambda: True)
    transcripcion = Job(1, "Transcribir", ["transcribe-audio"], stage="transcribe-audio")
    assert cola._is_cpu_transcription(transcripcion, "cpu")
    assert not cola._is_cpu_transcription(transcripcion, "auto")
    assert not cola._is_cpu_transcription(Job(2, "Analizar", ["analyze"], stage="analyze"), "cpu")


def test_el_evento_device_queda_en_el_paso_y_se_muestra(qapp):
    from zapada.app.tasks.job_widgets import group_detail, step_detail
    from zapada.app.tasks.step_groups import job_groups

    job = Job(1, "Transcribir", ["transcribe-audio"], status=JobStatus.RUNNING)
    apply_event(job, evento(event="plan", steps=[{"id": "load-model", "group": "transcribe-audio"},
                                                  {"id": "transcribe", "group": "transcribe-audio"}]), 0.0)
    apply_event(job, evento(event="device", step="transcribe", device="cpu"), 1.0)
    apply_event(job, evento(event="start", step="transcribe"), 2.0)
    apply_event(job, evento(event="progress", step="transcribe", done=3, total=10, unit="segments", rate=None,
                            remaining=None), 3.0)
    assert job.step("transcribe").device == "cpu"
    assert job.step("transcribe").status == StepStatus.RUNNING
    assert "on CPU (slower)" in step_detail(job.step("transcribe"), 3.0)
    assert "on CPU (slower)" in group_detail(job_groups(job)[0], 3.0)


# --- Transcripción de una pista a pedido (TRN-06) -------------------------------------------------------------------

def test_transcribir_una_pista_se_encola_con_sus_argumentos_y_se_encuentra_por_pista(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    bajo = cola.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass")
    assert bajo.arguments == ["transcribe-track", str(tmp_path), "--track", "bass", "--instrument", "bass-4-string",
                             "--instrument-choice", "user"]
    assert bajo.stage == "transcribe-track" and bajo.label == "Transcribe the part: Bass"
    assert bajo.before_start is not None
    assert cola.active_track_job(tmp_path, "bass") is bajo
    assert cola.active_track_job(tmp_path, "guitar") is None
    cola._finish(bajo, JobStatus.DONE, 0)
    assert cola.active_track_job(tmp_path, "bass") is None


def test_las_pistas_de_una_obra_se_transcriben_de_a_una_y_en_cpu(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    separacion = encolar(cola, tmp_path / "otra", "separate-stems")
    bajo = cola.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass")
    voz = cola.enqueue_track_transcription(tmp_path, "lead_vocals", "tenor", "Vocals")
    assert estados(separacion, bajo, voz) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED]
    cola._finish(bajo, JobStatus.DONE, 0)
    assert voz.status == JobStatus.RUNNING


def test_transcribir_una_pista_espera_a_la_separacion_de_su_obra(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    # Ninguna lectura de notas arranca hasta que termina toda la separación, curación de Otros incluida.
    bateria_separada = encolar(cola, tmp_path, "separate-drums")
    otros = encolar(cola, tmp_path, "separate-others")
    bateria = cola.enqueue_track_transcription(tmp_path, "drums", "drum-kit", "Drums")
    assert bateria.status == JobStatus.QUEUED
    cola._finish(bateria_separada, JobStatus.DONE, 0)
    assert bateria.status == JobStatus.QUEUED
    cola._finish(otros, JobStatus.DONE, 0)
    assert bateria.status == JobStatus.RUNNING


def test_antes_de_transcribir_de_nuevo_se_respaldan_las_notas_de_la_pista(cola_sin_procesos, tmp_path):
    from zapada.works.work import WorkPaths

    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-bass").write_text("{}", encoding="utf-8")
    job = cola_sin_procesos.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass")
    job.before_start(job)
    copies = list((paths.transcription_dir / "backups").glob("*-transcribe-track-bass/Transcripcion/midi/*"))
    assert [copy.name for copy in copies] == ["track-bass.notes.json"]


def test_otro_motor_se_encola_con_su_argumento_y_respalda_sus_candidatos(cola_sin_procesos, tmp_path):
    from zapada.works.work import WorkPaths

    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    for name in ("track-bass.notes.json", "track-bass.basic-pitch.candidates.json",
                 "track-bass.swift-f0.candidates.json"):
        (paths.midi_dir / name).write_text("{}", encoding="utf-8")
    job = cola_sin_procesos.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass", engine="basic-pitch")
    assert job.arguments == ["transcribe-track", str(tmp_path), "--track", "bass", "--instrument", "bass-4-string",
                             "--instrument-choice", "user", "--engine", "basic-pitch"]
    job.before_start(job)
    copies = list((paths.transcription_dir / "backups").glob("*-transcribe-track-bass/Transcripcion/midi/*"))
    # Solo los candidatos del motor que se rehace: los del otro no cambian.
    assert sorted(copy.name for copy in copies) == ["track-bass.basic-pitch.candidates.json", "track-bass.notes.json"]


def test_transkun_pedido_en_una_pista_espera_a_la_gpu(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    piano = encolar(cola, tmp_path / "a", "transcribe-audio")
    bajo = cola.enqueue_track_transcription(tmp_path / "b", "bass", "bass-4-string", "Bajo", engine="transkun")
    assert estados(piano, bajo) == [JobStatus.RUNNING, JobStatus.QUEUED]


def test_el_avance_por_pistas_se_lee_como_pista_de_total(qapp):
    from zapada.app.tasks.step_labels import format_progress_detail, step_label

    assert format_progress_detail(2, 6, "tracks", None, True) == "Track 2 of 6"
    assert step_label("detect-hits") == "Detect the drum hits"


def test_la_guitarra_y_el_bajo_van_en_la_cpu_sin_esperar_a_la_gpu(cola_sin_procesos, tmp_path):
    cola = cola_sin_procesos
    piano = encolar(cola, tmp_path / "a", "transcribe-audio")
    guitarra = cola.enqueue_track_transcription(tmp_path / "b", "guitar", "guitar", "Guitarra")
    bajo = cola.enqueue_track_transcription(tmp_path / "c", "bass", "bass-4-string", "Bajo")
    assert estados(piano, guitarra, bajo) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.RUNNING]


def test_el_sujeto_de_un_paso_queda_en_el_modelo_sin_cambiar_su_estado():
    job = Job(1, "Separar", ["separate-others"], status=JobStatus.RUNNING)
    plan(job, ("separate-others", 1))
    apply_event(job, evento(event="subject", step="separate-others", kind="heads", items=["organ"],
                            **{"pass": 1, "passes": 7}), 1.0)
    paso = job.step("separate-others")
    assert paso.subject == {"kind": "heads", "items": ["organ"], "pass": 1, "passes": 7}
    assert paso.status == StepStatus.PENDING
