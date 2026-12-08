"""Los errores de los procesos de fondo llegan como código, parámetros y detalle; la app los muestra en el idioma
vigente y los rehace al cambiarlo (docs/formats.md, docs/app.md)."""
import io
import json
import pickle
import re
import subprocess

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel

from zapada.app.i18n import install_language
from zapada.app.library.import_session import ImportSession, NewWorkRequest
from zapada.app.settings import AppSettings
from zapada.app.tasks import error_messages
from zapada.app.tasks.error_messages import (
    DECODE_ERRORS,
    MESSAGES,
    OPERATIONS,
    error_html,
    error_message,
    error_text,
    exception_text,
)
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.errors import CodedError, ErrorInfo
from zapada.progress import PREFIX, ProgressReporter, parse_line
from zapada.works.library import LibraryError
from zapada.works.work import WorkPaths

PLACEHOLDER = re.compile(r"{(\w+)}")


@pytest.fixture
def spanish(qapp):
    assert install_language("es")
    yield
    install_language("en")


def params_for(template: str) -> dict[str, str]:
    return {name: f"<{name}>" for name in PLACEHOLDER.findall(template)}


ALL_TEMPLATES = ([(code, build()) for code, build in MESSAGES.items()]
                 + [(f"command-failed/{name}", build()) for name, build in OPERATIONS.items()]
                 + [(f"decode-errors/{name}", build()) for name, build in DECODE_ERRORS.items()])


@pytest.mark.parametrize(("code", "english"), ALL_TEMPLATES, ids=[code for code, _ in ALL_TEMPLATES])
def test_cada_codigo_se_muestra_en_ingles_y_en_espanol_con_sus_parametros(qapp, code, english, spanish):
    params = params_for(english)
    base = code.split("/")[0]
    extra = {"operation": code.split("/")[1]} if base == "command-failed" else (
        {"media": code.split("/")[1]} if base == "decode-errors" else {})
    info = ErrorInfo(base, {**params, **extra})
    install_language("en")
    assert error_message(info) == english.format(**params)
    install_language("es")
    translated = error_message(info)
    assert translated != english.format(**params)
    assert all(value in translated for value in params.values())
    assert "{" not in translated and "—" not in translated and "–" not in translated


def test_un_codigo_desconocido_o_vacio_cae_en_el_mensaje_generico_con_su_detalle(qapp):
    assert error_message(ErrorInfo("codigo-inexistente")) == "The step failed"
    assert error_text(ErrorInfo("codigo-inexistente", detail="boom")) == "The step failed\nboom"
    assert error_text(ErrorInfo(detail="HTTP 404")) == "HTTP 404"
    assert error_message(ErrorInfo("command-failed", {"operation": "otra"})) == "The step failed"
    assert error_message(ErrorInfo("title-save-failed")) == "The step failed"


def test_el_detalle_crudo_va_debajo_y_escapado(qapp):
    html = error_html(ErrorInfo("midi-invalid", {"name": "a.mid"}, "<bad> & ugly"))
    assert html.startswith("a.mid is not a valid MIDI file<br>")
    assert "&lt;bad&gt; &amp; ugly" in html


def test_un_error_de_biblioteca_se_traduce_y_otro_se_muestra_tal_cual(qapp, spanish):
    assert exception_text(LibraryError("title-empty")) == "El título no puede estar vacío"
    assert exception_text(OSError("disco lleno")) == "disco lleno"


def test_el_protocolo_lleva_el_error_estructurado_de_ida_y_vuelta():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    with pytest.raises(CodedError), reporter.step("proxy"):
        raise CodedError("command-failed", "ffmpeg: no space", operation="proxy", exit_code=1)
    line = stream.getvalue().strip().splitlines()[-1]
    event = parse_line(line)
    assert event["error"] == {"code": "command-failed", "params": {"operation": "proxy", "exit_code": 1},
                              "detail": "ffmpeg: no space"}
    assert ErrorInfo.from_payload(event["error"]) == ErrorInfo(
        "command-failed", {"operation": "proxy", "exit_code": 1}, "ffmpeg: no space")
    assert ErrorInfo.from_payload("texto suelto") == ErrorInfo(detail="texto suelto")
    assert ErrorInfo.from_payload(None) == ErrorInfo()


def test_un_error_con_codigo_sobrevive_al_paso_entre_procesos():
    original = CodedError("midi-invalid", "detalle", name="a.mid")
    restored = pickle.loads(pickle.dumps(original))
    assert restored.info == original.info and isinstance(restored, CodedError)
    assert pickle.loads(pickle.dumps(LibraryError("title-empty"))).info.code == "title-empty"


def test_el_catalogo_cubre_los_codigos_que_lanzan_los_modulos():
    root = error_messages.__file__.rsplit("/src/", 1)[0]
    output = subprocess.run(["grep", "-rhoE", r'(Error|ErrorInfo)\(\s*"[a-z0-9-]+"', f"{root}/src/zapada",
                             f"{root}/engines", "--include=*.py", "--exclude-dir=.venv"],
                            capture_output=True, text=True, check=False).stdout
    raised = set(re.findall(r'"([a-z0-9-]+)"', output))
    known = set(MESSAGES) | {"command-failed", "decode-errors"}
    assert raised - known == set()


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


def fail_download(cola, trabajo):
    trabajo.status, trabajo.started_at = JobStatus.RUNNING, cola.clock()
    steps = [{"id": "download-video", "weight": 1, "group": "download"}]
    cola._consume(trabajo, PREFIX + json.dumps({"event": "plan", "steps": steps}) + "\n", is_final=False)
    failure = {"event": "fail", "step": "download-video", "error": {
        "code": "command-failed", "params": {"operation": "download-video", "exit_code": 1},
        "detail": "ERROR: HTTP Error 404"}}
    cola._consume(trabajo, PREFIX + json.dumps({"event": "start", "step": "download-video"}) + "\n"
                  + PREFIX + json.dumps(failure) + "\n", is_final=False)
    trabajo.error = trabajo.failed_step.error
    cola._finish(trabajo, JobStatus.FAILED, exit_code=1)


def test_el_popup_de_importacion_muestra_el_error_traducido_y_cambia_de_idioma(qtbot, cola, obra, tmp_path):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    trabajo = cola.enqueue("Import: Nocturno", ["fetch", "https://example.com/v", str(obra.root)], obra.root, "fetch",
                           work_title="Nocturno")
    sesion = ImportSession(cola, PipelineRunner(cola, ajustes), NewWorkRequest("https://example.com/v", "Nocturno",
                           False), "Nocturno", obra.root, trabajo)
    dialogo = TaskProgressDialog(sesion)
    qtbot.addWidget(dialogo)
    dialogo.show()
    fail_download(cola, trabajo)
    def error_visible():
        return next(fila.error.text() for fila in dialogo.step_rows if not fila.error.isHidden())

    assert "The video download failed (exit code 1)" in error_visible()
    assert "ERROR: HTTP Error 404" in error_visible()
    assert install_language("es")
    try:
        assert "Falló la descarga del video (código de salida 1)" in error_visible()
        assert "ERROR: HTTP Error 404" in error_visible()
    finally:
        install_language("en")


def test_el_panel_de_trabajos_muestra_el_error_traducido_y_cambia_de_idioma(qtbot, cola, obra, tmp_path):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    panel = JobsPanel(cola, PipelineRunner(cola, ajustes))
    qtbot.addWidget(panel)
    panel.set_work(obra.root, "Nocturno")
    panel.show()
    trabajo = cola.enqueue("Import: Nocturno", ["fetch", "x", str(obra.root)], obra.root, "fetch")
    fail_download(cola, trabajo)
    fila = panel.pipeline_view.rows["fetch"]
    fila.set_expanded(True)

    def textos():
        return [fila.status.text()] + [etiqueta.text() for etiqueta in fila.findChildren(QLabel)
                                       if etiqueta.objectName() == "StepError"]

    assert any("The video download failed (exit code 1)" in texto for texto in textos())
    assert install_language("es")
    try:
        assert any("Falló la descarga del video (código de salida 1)" in texto for texto in textos())
    finally:
        install_language("en")


def test_cada_codigo_del_catalogo_esta_documentado_en_formats():
    root = error_messages.__file__.rsplit("/src/", 1)[0]
    with open(f"{root}/docs/formats.md", encoding="utf-8") as document:
        documented = set(re.findall(r"^\| `([a-z0-9-]+)` \|", document.read(), re.M))
    assert set(MESSAGES) - documented == set()
