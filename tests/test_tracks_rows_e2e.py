"""Filas de "Transcribir las notas" sin pantalla y con clics reales: una por parte con su instrumento y motor en el
diálogo de progreso, reintentar la parte que falló, y el grupo de una parte que se despliega en sus pasos en el
panel de trabajos. Los eventos entran por JobQueue._consume con el mismo protocolo que emite el proceso."""
import io
import json

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.tasks.jobs import JobQueue, JobStatus, StepStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.settings import AppSettings
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.app.tasks.task_session import TaskSession
from zapada.works.pipeline import TRACKS_TRANSCRIPTION_STAGE
from zapada.progress import PlannedStep, ProgressReporter
from zapada.transcription.track_transcription import build_plan
from zapada.transcription.tracks_transcription import part_group, part_step
from zapada.works.work import WorkPaths

PARTS = [("bass", "bass-4-string", "swift-f0", False), ("drums", "drum-kit", "drum-hits", True)]


def eventos(escribir):
    """El texto que emitiría el proceso: lo que `escribir` le hace a un ProgressReporter."""
    salida = io.StringIO()
    escribir(ProgressReporter(salida))
    return salida.getvalue()


def plan_y_sujetos(reporter):
    reporter.plan([PlannedStep(part_step(key, step.id), step.weight, part_group(key))
                   for key, _, _, is_drums in PARTS for step in build_plan(is_drums)])
    for key, instrument, engine, is_drums in PARTS:
        reporter.subject(part_step(key, build_plan(is_drums)[0].id), "instrument", [instrument], engine=engine)


def primer_paso(key):
    is_drums = dict((parte[0], parte[3]) for parte in PARTS)[key]
    return part_step(key, build_plan(is_drums)[0].id)


@pytest.fixture
def cola(monkeypatch):
    cola = JobQueue()
    monkeypatch.setattr(cola, "_schedule", lambda: None)
    return cola


@pytest.fixture
def ajustes(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def obra(tmp_path):
    paths = WorkPaths(tmp_path / "obra")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Zamba", "source_url": "https://example.com/v"}))
    return paths


def encolar(cola, obra):
    return cola.enqueue("Transcribe the notes", [TRACKS_TRANSCRIPTION_STAGE, str(obra.root)], obra.root,
                        TRACKS_TRANSCRIPTION_STAGE, work_title="Zamba")


def empezar(cola, trabajo):
    trabajo.status = JobStatus.RUNNING
    trabajo.started_at = cola.clock()


@pytest.fixture
def dialogo(qtbot, cola, ajustes, obra):
    trabajo = encolar(cola, obra)
    sesion = TaskSession(cola, PipelineRunner(cola, ajustes), "Transcribe the notes", "Zamba", obra.root, [trabajo])
    vista = TaskProgressDialog(sesion)
    qtbot.addWidget(vista)
    vista.show()
    return vista


def test_una_fila_por_parte_con_instrumento_y_motor_y_reintentar_la_que_fallo(dialogo, cola, qtbot):
    trabajo = dialogo.session.jobs[0]
    empezar(cola, trabajo)
    cola._consume(trabajo, eventos(plan_y_sujetos), is_final=False)
    assert [fila.label.text() for fila in dialogo.step_rows] == ["Bass", "Drums"]
    cola._consume(trabajo, eventos(lambda reporter: reporter.start(primer_paso("bass"))), is_final=False)
    bajo, _bateria = dialogo.step_rows
    assert bajo.row.status == StepStatus.RUNNING
    assert bajo.detail.text().startswith("4-string bass  ·  SwiftF0")
    cola._consume(trabajo, eventos(lambda reporter: reporter.start(primer_paso("drums"))), is_final=False)
    assert dialogo.step_rows[1].detail.text().startswith("Drum kit  ·  drum hits")
    cola._consume(trabajo, eventos(lambda reporter: reporter.fail(primer_paso("drums"), "sin golpes")), False)
    cola._finish(trabajo, JobStatus.FAILED, exit_code=1)
    fallida = next(fila for fila in dialogo.step_rows if fila.label.text() == "Drums")
    assert fallida.row.status == StepStatus.FAILED
    assert not fallida.retry_button.isHidden()
    QTest.mouseClick(fallida.retry_button, Qt.MouseButton.LeftButton)
    [nuevo] = dialogo.session.jobs
    assert nuevo is not trabajo and nuevo.stage == TRACKS_TRANSCRIPTION_STAGE
    assert nuevo.status == JobStatus.QUEUED


@pytest.fixture
def panel(qtbot, cola, ajustes):
    vista = JobsPanel(cola, PipelineRunner(cola, ajustes))
    qtbot.addWidget(vista)
    vista.resize(900, 900)
    vista.show()
    return vista


def test_el_grupo_de_una_parte_se_despliega_en_sus_pasos_en_el_panel(panel, cola, obra, qtbot):
    trabajo = encolar(cola, obra)
    empezar(cola, trabajo)
    cola._consume(trabajo, eventos(plan_y_sujetos), is_final=False)
    cola._consume(trabajo, eventos(lambda reporter: reporter.start(primer_paso("bass"))), is_final=False)
    panel.set_work(obra.root, "Zamba")
    fila = panel.pipeline_view.rows[TRACKS_TRANSCRIPTION_STAGE]
    QTest.mouseClick(fila.chevron, Qt.MouseButton.LeftButton)
    assert fila.is_expanded
    grupos = fila.steps.rows
    assert [grupo.header.label.text() for grupo in grupos] == ["Bass", "Drums"]
    bajo = grupos[0]
    assert bajo.header.detail.text().startswith("4-string bass  ·  SwiftF0")
    assert bajo.steps.isHidden()
    qtbot.waitUntil(lambda: bajo.expand_button.height() > 0)
    QTest.mouseClick(bajo.expand_button, Qt.MouseButton.LeftButton)
    assert not bajo.steps.isHidden()
    nombres = [paso.label.text() for paso in bajo.step_rows]
    assert len(nombres) == len(build_plan(False)) and all(nombres)
    assert not any(nombre.startswith("bass:") for nombre in nombres)
