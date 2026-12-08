"""Falta de memoria de la GPU: un paso de IA que se queda sin VRAM mientras comparte la placa no se da por fallado,
vuelve a la cola y corre a solas; si falla también solo, se muestra un mensaje humano con el texto crudo en el detalle.

El motor es un script que habla el protocolo de progreso y sale con el código de falta de memoria (75); la cola corre
procesos reales de Qt y la máquina se simula con una lectura fija."""
from __future__ import annotations

import stat
import sys
from pathlib import Path


from zapada.runtime import resource_budget as budget
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.error_messages import error_text
from zapada.app.i18n import install_language
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.tasks.pipeline_view import StageRow
from zapada.works.pipeline import StageState, StageStatus
from zapada.works.work import WorkPaths

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
RAW_TORCH_TEXT = "CUDA out of memory. Tried to allocate 566.00 MiB. GPU 0 has a total capacity of 7.71 GiB"
FAKE_ENGINE = '''#!{python}
"""motor simulado: separate-others se queda sin memoria las veces que dice `failures` (cuenta en un archivo)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.errors import EXIT_GPU_MEMORY, GPU_OUT_OF_MEMORY, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter

stage = sys.argv[1]
reporter = ProgressReporter(sys.stdout)
reporter.plan([PlannedStep(stage)])
reporter.start(stage)
sys.stdout.flush()
counter = Path({counter!r})
if stage == "separate-others":
    runs = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(runs + 1))
    if runs < {failures}:
        time.sleep(0.4)
        reporter.fail(stage, ErrorInfo(GPU_OUT_OF_MEMORY, detail={raw!r}))
        sys.exit(EXIT_GPU_MEMORY)
else:
    time.sleep(1.5)
reporter.done(stage)
'''


def make_queue(monkeypatch, tmp_path: Path, failures: int) -> tuple[JobQueue, Path, list]:
    engine = tmp_path / "fake_engine.py"
    counter = tmp_path / "runs.txt"
    engine.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), counter=str(counter),
                                         failures=failures, raw=RAW_TORCH_TEXT), encoding="utf-8")
    engine.chmod(engine.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(engine)])
    monkeypatch.setattr(jobs_module, "USAGE_SAMPLE_MILLISECONDS", 100)
    recorded: list = []
    queue = JobQueue(parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC),
                     read_machine=lambda: budget.Machine(24000, 32000, 12),
                     has_gpu=lambda: True, read_step_usage=lambda pid: (1000, 1000),
                     record_peak=lambda *arguments: recorded.append(arguments))
    return queue, counter, recorded


def wait_for_idle(qtbot, queue: JobQueue) -> None:
    qtbot.waitUntil(lambda: not queue.has_active_jobs(), timeout=30000)


def test_un_paso_sin_memoria_que_compartia_la_gpu_se_reintenta_a_solas_y_termina_sin_fallar(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=1)
    finished = []
    queue.job_finished.connect(finished.append)
    neighbor = queue.enqueue("Transcribir", ["transcribe-audio", str(tmp_path / "a")], tmp_path / "a",
                             "transcribe-audio")
    others = queue.enqueue("Otros", ["separate-others", str(tmp_path / "b")], tmp_path / "b", "separate-others")
    assert [neighbor.status, others.status] == [JobStatus.RUNNING, JobStatus.RUNNING]
    wait_for_idle(qtbot, queue)
    assert [job.status for job in (neighbor, others)] == [JobStatus.DONE, JobStatus.DONE]
    assert JobStatus.FAILED not in [job.status for job in finished]
    assert counter.read_text() == "2"
    assert others.is_exclusive and others.mega_pass_size == budget.MEGA_BASE_PASS_SIZE
    assert not others.error


def test_el_reintento_espera_a_que_el_vecino_termine_y_corre_sin_otro_paso_de_ia(qtbot, monkeypatch, tmp_path):
    queue, _, _ = make_queue(monkeypatch, tmp_path, failures=1)
    overlaps = []
    queue.job_changed.connect(lambda job: overlaps.append(
        job.is_exclusive and job.status == JobStatus.RUNNING and len(queue.running_jobs()) > 1))
    queue.enqueue("Transcribir", ["transcribe-audio", str(tmp_path / "a")], tmp_path / "a", "transcribe-audio")
    queue.enqueue("Otros", ["separate-others", str(tmp_path / "b")], tmp_path / "b", "separate-others")
    wait_for_idle(qtbot, queue)
    assert not any(overlaps)


def test_si_falla_por_memoria_tambien_a_solas_muestra_el_mensaje_humano_con_el_texto_crudo_y_reintentar(
        qtbot, monkeypatch, tmp_path):
    install_language("es")
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=5)
    queue.enqueue("Transcribir", ["transcribe-audio", str(tmp_path / "a")], tmp_path / "a", "transcribe-audio")
    others = queue.enqueue("Otros", ["separate-others", str(tmp_path / "b")], tmp_path / "b", "separate-others")
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.FAILED
    assert counter.read_text() == "2"
    assert others.error.is_gpu_memory and others.error.detail == RAW_TORCH_TEXT
    message = error_text(others.error)
    assert message.startswith("La GPU se quedó sin memoria")
    row = StageRow("separate-others")
    qtbot.addWidget(row)
    row.show_state(WorkPaths(tmp_path / "b"), StageState("separate-others", StageStatus.MISSING), None, others, "", 0.0)
    assert message in row.status.text()
    assert row.action.text() == "Reintentar" and row.action.isEnabled()


def test_un_paso_que_se_queda_sin_memoria_estando_solo_no_se_reintenta(qtbot, monkeypatch, tmp_path):
    queue, counter, _ = make_queue(monkeypatch, tmp_path, failures=5)
    others = queue.enqueue("Otros", ["separate-others", str(tmp_path / "b")], tmp_path / "b", "separate-others")
    wait_for_idle(qtbot, queue)
    assert others.status == JobStatus.FAILED and counter.read_text() == "1"


def test_un_paso_que_termina_bien_deja_su_pico_en_lo_aprendido(qtbot, monkeypatch, tmp_path):
    queue, _, recorded = make_queue(monkeypatch, tmp_path, failures=0)
    monkeypatch.setattr(jobs_module, "read_audio_seconds", lambda paths: 180.0)
    queue.enqueue("Transcribir", ["transcribe-audio", str(tmp_path / "a")], tmp_path / "a", "transcribe-audio")
    wait_for_idle(qtbot, queue)
    assert recorded and recorded[0][0] == "transcribe-audio" and recorded[0][1] == 1000 and recorded[0][3] == 180.0
