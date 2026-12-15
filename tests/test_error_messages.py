"""The background process errors arrive as code, parameters and detail; the app shows them in the current language and
rebuilds them when it changes (docs/formats.md, docs/app.md)."""
import io
import json
import pickle
import re
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel

from zapada.app.i18n import install_language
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
from zapada.app.tasks.import_session import ImportSession, NewWorkRequest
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
def test_every_code_shows_in_english_and_spanish_with_its_parameters(qapp, code, english, spanish):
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


def test_an_unknown_or_empty_code_falls_back_to_the_generic_message_with_its_detail(qapp):
    assert error_message(ErrorInfo("codigo-inexistente")) == "The step failed"
    assert error_text(ErrorInfo("codigo-inexistente", detail="boom")) == "The step failed\nboom"
    assert error_text(ErrorInfo(detail="HTTP 404")) == "HTTP 404"
    assert error_message(ErrorInfo("command-failed", {"operation": "otra"})) == "The step failed"
    assert error_message(ErrorInfo("title-save-failed")) == "The step failed"


def test_the_raw_detail_goes_below_and_escaped(qapp):
    html = error_html(ErrorInfo("midi-invalid", {"name": "a.mid"}, "<bad> & ugly"))
    assert html.startswith("a.mid is not a valid MIDI file<br>")
    assert "&lt;bad&gt; &amp; ugly" in html


def test_a_library_error_is_translated_and_any_other_is_shown_as_is(qapp, spanish):
    assert exception_text(LibraryError("title-empty")) == "El título no puede estar vacío"
    assert exception_text(OSError("disco lleno")) == "disco lleno"


def test_the_protocol_carries_the_structured_error_both_ways():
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
    assert ErrorInfo.from_payload("loose text") == ErrorInfo(detail="loose text")
    assert ErrorInfo.from_payload(None) == ErrorInfo()


def test_an_error_with_a_code_survives_the_trip_between_processes():
    original = CodedError("midi-invalid", "detalle", name="a.mid")
    restored = pickle.loads(pickle.dumps(original))
    assert restored.info == original.info and isinstance(restored, CodedError)
    assert pickle.loads(pickle.dumps(LibraryError("title-empty"))).info.code == "title-empty"


def test_the_catalog_covers_the_codes_the_modules_raise():
    root = error_messages.__file__.rsplit("/src/", 1)[0]
    output = subprocess.run(["grep", "-rhoE", r'(Error|ErrorInfo)\(\s*"[a-z0-9-]+"', f"{root}/src/zapada",
                             f"{root}/engines", "--include=*.py", "--exclude-dir=.venv"],
                            capture_output=True, text=True, check=False).stdout
    raised = set(re.findall(r'"([a-z0-9-]+)"', output))
    known = set(MESSAGES) | {"command-failed", "decode-errors"}
    assert raised - known == set()


@pytest.fixture
def job_queue(monkeypatch):
    job_queue = JobQueue()
    monkeypatch.setattr(job_queue, "_schedule", lambda: None)
    return job_queue


@pytest.fixture
def work_paths(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Nocturno"}))
    return paths


def fail_download(job_queue, job):
    job.status, job.started_at = JobStatus.RUNNING, job_queue.clock()
    steps = [{"id": "download-video", "weight": 1, "group": "download"}]
    job_queue._consume(job, PREFIX + json.dumps({"event": "plan", "steps": steps}) + "\n", is_final=False)
    failure = {"event": "fail", "step": "download-video", "error": {
        "code": "command-failed", "params": {"operation": "download-video", "exit_code": 1},
        "detail": "ERROR: HTTP Error 404"}}
    job_queue._consume(job, PREFIX + json.dumps({"event": "start", "step": "download-video"}) + "\n"
                  + PREFIX + json.dumps(failure) + "\n", is_final=False)
    job.error = job.failed_step.error
    job_queue._finish(job, JobStatus.FAILED, exit_code=1)


def test_the_import_popup_shows_the_translated_error_and_changes_language(qtbot, job_queue, work_paths, tmp_path):
    app_settings = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    job = job_queue.enqueue("Import: Nocturno", ["fetch", "https://example.com/v", str(work_paths.root)],
                            work_paths.root, "fetch", work_title="Nocturno")
    request = NewWorkRequest("https://example.com/v", "Nocturno", False)
    session = ImportSession(job_queue, PipelineRunner(job_queue, app_settings), request, "Nocturno", work_paths.root,
                            job)
    dialog = TaskProgressDialog(session)
    qtbot.addWidget(dialog)
    dialog.show()
    fail_download(job_queue, job)
    def error_label():
        return next(row.error for row in dialog.step_rows if not row.error.isHidden())

    # The row shows the translated message of the code; the raw text of the engine stays in its tooltip.
    assert "The video download failed (exit code 1)" in error_label().text()
    assert "ERROR: HTTP Error 404" in error_label().toolTip()
    assert install_language("es")
    try:
        assert "Falló la descarga del video (código de salida 1)" in error_label().text()
        assert "ERROR: HTTP Error 404" in error_label().toolTip()
    finally:
        install_language("en")


def test_the_jobs_panel_shows_the_translated_error_and_changes_language(qtbot, job_queue, work_paths, tmp_path):
    app_settings = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    panel = JobsPanel(job_queue, PipelineRunner(job_queue, app_settings))
    qtbot.addWidget(panel)
    panel.set_work(work_paths.root, "Nocturno")
    panel.show()
    job = job_queue.enqueue("Import: Nocturno", ["fetch", "x", str(work_paths.root)], work_paths.root, "fetch")
    fail_download(job_queue, job)
    row = panel.pipeline_view.rows["fetch"]
    row.set_expanded(True)

    def row_texts():
        return [row.status.text()] + [label.text() for label in row.findChildren(QLabel)
                                       if label.objectName() == "StepError"]

    assert any("The video download failed (exit code 1)" in text for text in row_texts())
    assert install_language("es")
    try:
        assert any("Falló la descarga del video (código de salida 1)" in text for text in row_texts())
    finally:
        install_language("en")


def test_every_catalog_code_is_documented_in_formats():
    root = Path(error_messages.__file__).resolve().parents[4]
    document = (root / "docs" / "formats.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\| `([a-z0-9-]+)` \|", document, re.M))
    assert set(MESSAGES) - documented == set()
