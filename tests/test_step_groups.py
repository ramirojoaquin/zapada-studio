"""Pasos agrupados: el estado, la barra y el error de cada grupo salen de sus pasos, y el paso interno no se ve."""
import json

import pytest

from zapada.app.tasks.jobs import JobQueue, JobStatus, StepStatus
from zapada.app.tasks.step_groups import job_groups
from zapada.errors import ErrorInfo


def evento(**campos):
    return "@@zapada-progress " + json.dumps(campos) + "\n"


PLAN = evento(event="plan", steps=[
    {"id": "metadata", "weight": 1, "group": "download"},
    {"id": "download-video", "weight": 4, "group": "download"},
    {"id": "download-audio", "weight": 2, "group": "download"},
    {"id": "proxy", "weight": 3, "group": "prepare-video"},
    {"id": "work-file", "weight": 1, "group": "prepare-video"},
])


@pytest.fixture
def cola(monkeypatch):
    cola = JobQueue()
    monkeypatch.setattr(cola, "_schedule", lambda: None)
    return cola


@pytest.fixture
def trabajo(cola, tmp_path):
    trabajo = cola.enqueue("Import", ["fetch"], tmp_path, "fetch")
    trabajo.status = JobStatus.RUNNING
    trabajo.started_at = cola.clock()
    cola._consume(trabajo, PLAN, is_final=False)
    return trabajo


def alimentar(cola, trabajo, *eventos):
    cola._consume(trabajo, "".join(eventos), is_final=False)


def test_los_pasos_se_juntan_por_grupo_en_orden(trabajo):
    grupos = job_groups(trabajo)
    assert [grupo.id for grupo in grupos] == ["download", "prepare-video"]
    assert [paso.id for paso in grupos[0].steps] == ["metadata", "download-video", "download-audio"]


def test_el_paso_interno_no_se_ve_pero_cuenta_para_el_grupo(cola, trabajo):
    grupo = job_groups(trabajo)[1]
    assert [paso.id for paso in grupo.visible_steps] == ["proxy"]
    alimentar(cola, trabajo, evento(event="start", step="proxy"), evento(event="done", step="proxy"))
    assert job_groups(trabajo)[1].status == StepStatus.RUNNING
    alimentar(cola, trabajo, evento(event="start", step="work-file"), evento(event="done", step="work-file"))
    assert job_groups(trabajo)[1].status == StepStatus.DONE


def test_dos_grupos_corren_a_la_vez(cola, trabajo):
    alimentar(cola, trabajo, evento(event="start", step="download-video"), evento(event="start", step="proxy"))
    assert [grupo.status for grupo in job_groups(trabajo)] == [StepStatus.RUNNING, StepStatus.RUNNING]


def test_la_barra_de_descarga_suma_los_bytes_de_los_dos_flujos(cola, trabajo):
    alimentar(cola, trabajo,
              evento(event="start", step="download-video"), evento(event="start", step="download-audio"),
              evento(event="progress", step="download-video", done=100, total=300, unit="bytes", rate=10),
              evento(event="progress", step="download-audio", done=100, total=100, unit="bytes", rate=5))
    pooled = job_groups(trabajo)[0].pooled_bytes()
    assert (pooled.done, pooled.total, pooled.rate) == (200, 400, 15)


def test_sin_total_conocido_la_barra_es_indeterminada(cola, trabajo):
    alimentar(cola, trabajo, evento(event="start", step="metadata"))
    grupo = job_groups(trabajo)[0]
    assert grupo.status == StepStatus.RUNNING
    assert grupo.fraction is None


def test_un_paso_que_falla_deja_el_error_en_la_fila_del_grupo(cola, trabajo):
    alimentar(cola, trabajo, evento(event="start", step="download-audio"),
              evento(event="fail", step="download-audio", error="sin red"))
    cola._finish(trabajo, JobStatus.FAILED, exit_code=1)
    grupo = job_groups(trabajo)[0]
    assert grupo.status == StepStatus.FAILED
    assert (grupo.failed_step_id, grupo.error) == ("download-audio", ErrorInfo(detail="sin red"))
    assert job_groups(trabajo)[1].status == StepStatus.CANCELLED


def test_un_grupo_terminado_marca_el_100_por_ciento(cola, trabajo):
    for paso in ("metadata", "download-video", "download-audio"):
        alimentar(cola, trabajo, evento(event="start", step=paso), evento(event="done", step=paso))
    grupo = job_groups(trabajo)[0]
    assert grupo.status == StepStatus.DONE and grupo.fraction == 1.0


def test_un_paso_sin_grupo_es_un_grupo_de_un_solo_paso(cola, tmp_path):
    trabajo = cola.enqueue("Pasos", ["x"], tmp_path, "fetch")
    cola._consume(trabajo, evento(event="plan", steps=[{"id": "a", "weight": 1}, {"id": "b", "weight": 1}]),
                  is_final=False)
    assert [grupo.id for grupo in job_groups(trabajo)] == ["a", "b"]
