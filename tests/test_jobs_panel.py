"""Panel de trabajos sin pantalla: estado del pipeline de una obra, rehacer con confirmación, correr lo que
falta, tarjetas de actividad y el avance en la biblioteca."""
import json
import os

import pytest
from PySide6.QtCore import QPoint, QRect, QSettings
from PySide6.QtWidgets import QApplication

from piano_lab.app.jobs import JobQueue, JobStatus
from piano_lab.app.jobs_panel import JobsPanel
from piano_lab.app.pipeline_runner import PipelineRunner
from piano_lab.app.settings import AppSettings
from piano_lab.work import WorkPaths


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
    monkeypatch.setattr(cola, "_start_next", lambda: None)
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    vista = JobsPanel(cola, PipelineRunner(cola, ajustes))
    qtbot.addWidget(vista)
    vista.resize(1400, 520)
    vista.show()
    return vista


def test_muestra_el_estado_de_cada_paso(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    filas = panel.pipeline_view.rows
    assert filas["fetch"].status.text().startswith("Done")
    assert filas["transcribe-audio"].action.text() == "Redo"
    assert filas["analyze"].action.text() == "Run"
    assert filas["transcribe-video"].action.isEnabled() is False
    assert "falling notes" in filas["transcribe-video"].action.toolTip()
    assert filas["fuse"].action.isEnabled() is False
    assert filas["score"].action.isEnabled()
    assert panel.pipeline_view.remaining_button.isEnabled()
    assert "Analyze" in panel.pipeline_view.remaining_button.toolTip() or \
        "analy" in panel.pipeline_view.remaining_button.toolTip().lower()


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


def test_correr_lo_que_falta_encola_un_grupo_y_muestra_su_tarjeta(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    panel.pipeline_view.video_check.setChecked(True)
    panel.pipeline_view.remaining_button.click()
    etapas = [job.stage for job in panel.queue.jobs]
    assert etapas == ["analyze", "transcribe-video", "fuse", "score"]
    assert len(panel.activity.cards) == 1
    assert not panel.pipeline_view.remaining_button.isEnabled()
    assert panel.pipeline_view.rows["fuse"].status.text() == "Queued"
    video = panel.queue.jobs[1]
    video.status, video.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._consume(video, '@@piano-lab-progress {"event": "plan", "steps": [{"id": "scan", "weight": 1}]}\n'
                         '@@piano-lab-progress {"event": "progress", "step": "scan", "done": 40, "total": 100, '
                         '"unit": "frames", "rate": 20.0, "remaining": 3.0}\n', is_final=False)
    fila = panel.pipeline_view.rows["transcribe-video"]
    assert fila.action.text() == "Cancel"
    assert fila.running_box.isVisible()
    assert "40" in fila.status.text()
    panel.reveal_job(video, open_log=True)
    seccion = panel.activity.section_for(video)
    assert seccion.is_expanded and seccion.log.is_open


def test_paso_que_fallo_muestra_el_error_y_reintentar(panel, obra):
    panel.set_work(obra.root, "Nocturno")
    job = panel.pipeline_view.runner.run_stage(obra.root, "analyze")
    job.status, job.started_at = JobStatus.RUNNING, panel.queue.clock()
    panel.queue._current = job
    panel.queue._consume(job, '@@piano-lab-progress {"event": "fail", "step": "cqt", "error": "sin memoria"}\n',
                         is_final=True)
    job.error = "sin memoria"
    panel.queue._finish(job, JobStatus.FAILED, exit_code=1)
    fila = panel.pipeline_view.rows["analyze"]
    assert "Failed" in fila.status.text() and "sin memoria" in fila.status.text()
    assert fila.action.text() == "Retry"
    assert fila.log_button.isVisible()
    tarjeta = panel.activity.cards[("job", job.id)]
    assert tarjeta.property("state") == "failed"


def test_la_biblioteca_repinta_solo_cuando_cambia_el_pixel(qtbot):
    from pathlib import Path

    from piano_lab.app.library_view import LibraryModel
    modelo = LibraryModel()
    cambios = []
    modelo.dataChanged.connect(lambda first, _last: cambios.append(first.row()))
    from piano_lab import library
    raiz = Path("/obras/a")
    modelo.set_entries([library.WorkEntry(raiz, "A", False, 10.0, "")])
    modelo.set_activity({raiz: 0.5})
    modelo.set_activity({raiz: 0.5001})
    assert cambios == [0]
    modelo.set_activity({})
    assert cambios == [0, 0]
    assert modelo.activity_fraction(raiz) == (False, None)


@pytest.mark.parametrize("ancho", [1000, 2000])
def test_el_encabezado_de_cada_columna_no_superpone_sus_widgets(panel, obra, ancho):
    panel.resize(ancho, 520)
    panel.set_work(obra.root, "Nocturno")
    panel.show()
    QApplication.processEvents()
    columnas = (panel.pipeline_view.header, panel.activity.header)
    assert panel.pipeline_view.width() >= 360 and panel.activity.width() >= 360
    for cabecera in columnas:
        hijos = [w for w in (cabecera.lead, cabecera.actions) if w.isVisible()]
        zonas = [QRect(w.mapTo(cabecera, QPoint(0, 0)), w.size()) for w in hijos]
        assert not zonas[0].intersects(zonas[1])
        for zona in zonas:
            assert cabecera.rect().contains(zona)
