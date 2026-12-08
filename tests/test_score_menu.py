"""Menú Partitura de la barra de la obra (clics reales), ScoreActions y TaskSession."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from zapada.app import main_window
from zapada.app.work import score_actions
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work.score_actions import ScoreFormat
from zapada.app.settings import AppSettings
from zapada.app.work.stage_bars import RollToolbar
from zapada.app.tasks.task_session import TaskRequest, TaskSession
from zapada.works.work import WorkPaths


def crear_obra(base: Path, nombre: str, con_midi: bool = True) -> Path:
    root = base / nombre
    transcripcion = root / "Transcripcion"
    (transcripcion / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    (root / "Video" / "original.mkv").write_text("video")
    documento = {"version": 1, "title": nombre, "duration": 10.0, "created": "2026-01-01T00:00:00+00:00",
                 "source_url": "https://example.com/v", "kind": "video"}
    (transcripcion / "obra.json").write_text(json.dumps(documento))
    if con_midi:
        (transcripcion / "midi" / "audio.notes.json").write_text("{}")
        (transcripcion / "midi" / "audio.mid").write_bytes(b"MThd-audio")
    return root


def dejar_partitura(root: Path) -> None:
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    for sufijo in ("musicxml", "tempo.json"):
        (paths.score_dir / f"audio.{sufijo}").write_text("<score/>")
    (paths.score_dir / "audio.pdf").write_bytes(b"%PDF-score")


@pytest.fixture
def ventana(qtbot, tmp_path, monkeypatch):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    ventana = main_window.MainWindow(ajustes)
    qtbot.addWidget(ventana)
    monkeypatch.setattr(ventana.queue, "_schedule", lambda: None)
    return ventana


def clic_en_accion(menu, accion) -> None:
    menu.popup(menu.mapToGlobal(menu.rect().topLeft()))
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(accion).center())


def test_el_menu_partitura_de_la_barra_emite_ver_y_cada_exportacion_con_clics(qtbot):
    barra = RollToolbar()
    qtbot.addWidget(barra)
    barra.show()
    with qtbot.waitSignal(barra.score_view_requested, timeout=2000):
        clic_en_accion(barra.score_menu, barra.view_score_action)
    for extension in ("pdf", "musicxml", "mid"):
        with qtbot.waitSignal(barra.score_export_requested, timeout=2000) as senal:
            clic_en_accion(barra.score_menu, barra.export_actions[extension])
        assert senal.args == [extension]


def test_el_menu_partitura_se_abre_con_un_clic_en_el_boton(qtbot):
    barra = RollToolbar()
    qtbot.addWidget(barra)
    barra.show()
    QTest.mouseClick(barra.score_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(barra.score_menu.isVisible, timeout=2000)
    assert [accion.text() for accion in barra.score_menu.actions() if accion.text()] == [
        "View score", "Export PDF...", "Export MusicXML...", "Export MIDI..."]
    barra.score_menu.close()


def test_ver_la_partitura_lista_abre_el_pdf_sin_encolar(ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path, "obra")
    dejar_partitura(root)
    abiertos = []
    monkeypatch.setattr(score_actions, "open_with_system", lambda path: abiertos.append(path) or True)
    ventana.score_actions.view(root, "obra")
    assert abiertos == [WorkPaths(root).score_dir / "audio.pdf"]
    assert not ventana.queue.jobs


def test_ver_la_partitura_que_falta_la_encola_y_la_abre_al_terminar(ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path, "obra")
    abiertos = []
    monkeypatch.setattr(score_actions, "open_with_system", lambda path: abiertos.append(path) or True)
    ventana.score_actions.view(root, "obra")
    assert [job.stage for job in ventana.queue.jobs] == ["score"]
    assert not abiertos
    dejar_partitura(root)
    ventana.queue._finish(ventana.queue.jobs[0], JobStatus.DONE, exit_code=0)
    assert abiertos == [WorkPaths(root).score_dir / "audio.pdf"]


def test_exportar_musicxml_copia_el_archivo(ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path, "obra")
    dejar_partitura(root)
    destino = tmp_path / "salida.musicxml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destino), ""))
    mensajes = []
    ventana.score_actions.message_posted.connect(lambda texto, tipo: mensajes.append(tipo))
    ventana.score_actions.export(root, "obra", ScoreFormat.MUSICXML)
    assert destino.read_text() == "<score/>"
    assert mensajes == ["success"]


def test_exportar_el_midi_no_genera_la_partitura(ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path, "obra")
    destino = tmp_path / "salida.mid"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destino), ""))
    ventana.score_actions.export(root, "obra", ScoreFormat.MIDI)
    assert destino.read_bytes() == b"MThd-audio"
    assert not ventana.queue.jobs


def test_un_error_al_copiar_se_avisa_sin_romper(ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path, "obra")
    dejar_partitura(root)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(tmp_path / "no" / "x.pdf"), ""))
    mensajes = []
    ventana.score_actions.message_posted.connect(lambda texto, tipo: mensajes.append(tipo))
    ventana.score_actions.export(root, "obra", ScoreFormat.PDF)
    assert mensajes == ["error"]


def test_la_sesion_cuenta_pasos_y_hace_lo_final_al_terminar(ventana, tmp_path):
    root = crear_obra(tmp_path, "obra")
    hechos = []
    pedido = TaskRequest(root, "obra", lambda: "Generating score",
                         lambda: [ventana.runner.run_stage(root, "score")], lambda: "Hacer", lambda: hechos.append(1))
    sesion = TaskSession.from_request(ventana.queue, ventana.runner, pedido, pedido.enqueue())
    avisos = []
    sesion.changed.connect(lambda: avisos.append(1))
    assert sesion.heading_text == "Generating score"
    assert sesion.has_final_action and sesion.final_text == "Hacer"
    assert sesion.is_active and not sesion.is_succeeded
    assert sesion.counts() == (0, 1)
    ventana.queue._finish(sesion.jobs[0], JobStatus.DONE, exit_code=0)
    assert avisos
    assert sesion.is_succeeded and sesion.counts() == (1, 1)
    sesion.finish()
    assert hechos == [1] and sesion.has_finished


def test_la_sesion_reintenta_el_paso_que_fallo(ventana, tmp_path):
    root = crear_obra(tmp_path, "obra")
    trabajo = ventana.runner.run_stage(root, "score")
    sesion = TaskSession(ventana.queue, ventana.runner, lambda: "x", "obra", root, [trabajo])
    ventana.queue._finish(trabajo, JobStatus.FAILED, exit_code=1)
    assert sesion.has_failure and not sesion.is_active
    sesion.retry(sesion.failed_row().job)
    assert trabajo not in sesion.jobs
    assert [job.stage for job in sesion.jobs] == ["score"]
    assert sesion.jobs[0].status == JobStatus.QUEUED and sesion.is_active
    ventana.queue._finish(sesion.jobs[0], JobStatus.DONE, exit_code=0)


def crear_obra_de_partitura(base: Path, fuente: str) -> Path:
    root = crear_obra(base, "partitura", con_midi=False)
    documento = root / "Transcripcion" / "obra.json"
    datos = json.loads(documento.read_text())
    datos["kind"] = "score"
    documento.write_text(json.dumps(datos))
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    (paths.score_dir / f"{fuente}.musicxml").write_text("<score/>")
    (paths.score_dir / f"{fuente}.pdf").write_bytes(b"%PDF-score")
    return root


@pytest.mark.parametrize("fuente", ["notation", "omr"])
def test_una_obra_de_partitura_exporta_la_que_ya_tiene_sin_encolar_nada(ventana, tmp_path, monkeypatch, fuente):
    root = crear_obra_de_partitura(tmp_path, fuente)
    destino = tmp_path / "salida.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destino), ""))
    pedidos = []
    ventana.score_actions.task_requested.connect(pedidos.append)
    ventana.score_actions.export(root, "partitura", ScoreFormat.PDF)
    assert destino.read_bytes() == b"%PDF-score"
    assert pedidos == []


def test_el_paso_en_curso_muestra_con_que_procesador_corre(ventana):
    from zapada.app.tasks.jobs import Job, StepProgress, StepStatus
    from zapada.app.tasks.pipeline_view import describe_running

    job = Job(id=1, label="x", arguments=[], status=JobStatus.RUNNING)
    job.steps = [StepProgress(id="transcribe-audio", status=StepStatus.RUNNING, device="cpu")]
    assert "CPU" in describe_running(job, 0.0)
