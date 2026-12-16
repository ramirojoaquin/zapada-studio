"""Report a problem (without Qt): ALTCHA v2 challenge against the altcha-lib vectors, anonymous diagnostic, receiver
errors and issue and mail URLs."""
from __future__ import annotations

import base64
import json
import socket
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, urlparse

import pytest
from report_server import ReportServer, load_vectors

from zapada import problem_report, project

VECTORS = load_vectors()


@pytest.fixture
def report_server(monkeypatch):
    server = ReportServer().start()
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, server.url)
    yield server
    server.stop()


@pytest.mark.parametrize("name", sorted(VECTORS["cases"]))
def test_the_python_solver_gives_the_same_solution_as_altcha_lib(name):
    case = VECTORS["cases"][name]
    payload = json.loads(base64.b64decode(problem_report.solve_challenge(case["challenge"])))
    assert payload["challenge"] == case["challenge"]
    assert payload["solution"] == case["solution"]


def test_an_unrecognized_challenge_is_a_captcha_error():
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.solve_challenge({"parameters": {"algorithm": "SHA-1"}})
    assert error.value.kind == problem_report.KIND_CAPTCHA


def test_the_diagnostic_carries_no_personal_paths_or_environment_variables(monkeypatch):
    monkeypatch.setenv("ZAPADA_TEST_SECRET", "value-that-must-not-leak")
    monkeypatch.setattr(problem_report, "read_gpu",
                        lambda: {"backend": "rocm", "name": "Test GPU", "driver": "1.2"})
    diagnostics = problem_report.collect_diagnostics()
    assert set(diagnostics) == {"app_version", "os", "python", "pyside6", "gpu", "torch", "engines"}
    assert diagnostics["gpu"] == {"backend": "rocm", "name": "Test GPU", "driver": "1.2"}
    assert set(diagnostics["engines"]) == set(problem_report.ENGINES)
    text = json.dumps(diagnostics)
    assert "value-that-must-not-leak" not in text
    assert str(Path.home()) not in text


def test_anonymizes_the_home_and_the_user(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/maria")))
    monkeypatch.setattr(problem_report.getpass, "getuser", lambda: "maria")
    text = "failed /home/maria/Documents/work.json of maria (maria2 is not her)"
    assert problem_report.anonymize(text) == "failed ~/Documents/work.json of <user> (maria2 is not her)"
    assert problem_report.anonymize_value({"a": ["/home/maria/x"], "n": 3}) == {"a": ["~/x"], "n": 3}
    # The home in the system's own spelling too (with backslashes on Windows).
    assert problem_report.anonymize(f"at {Path('/home/maria') / 'x'}") == f"at {Path('~') / 'x'}"


def test_without_a_gpu_the_diagnostic_keeps_working(monkeypatch):
    monkeypatch.setattr(problem_report.device, "run_tool", lambda command: None)
    monkeypatch.setattr(problem_report.device, "is_apple_silicon", lambda: False)
    monkeypatch.setattr(problem_report.device, "has_nvidia_driver", lambda: False)
    monkeypatch.setattr(problem_report.device, "read_torch_build", lambda: None)
    assert problem_report.read_gpu() is None
    assert problem_report.collect_diagnostics()["gpu"] is None


@pytest.mark.parametrize("build, tool_output, expected_backend", [
    ("2.14.1+cu126", "NVIDIA GeForce GPU NVIDIA de 8 GB, 595.71", "cuda"),
    ("2.14.1+rocm7.14", json.dumps({"card0": {"Card Series": "AMD Radeon RX 7900 XTX"}}), "rocm"),
    ("2.14.1+xpu", json.dumps({"device_list": [{"device_name": "Intel Arc A770"}]}), "xpu")])
def test_the_diagnostic_states_the_backend_and_the_card_name_of_each_brand(
        monkeypatch, build, tool_output, expected_backend):
    monkeypatch.setattr(problem_report.device, "read_torch_build", lambda: build)
    monkeypatch.setattr(problem_report.device, "run_tool", lambda command: tool_output)
    monkeypatch.setattr(problem_report.device.sys, "platform", "linux")  # the tools of the 3 brands as Linux runs them
    gpu = problem_report.collect_diagnostics()["gpu"]
    assert gpu["backend"] == expected_backend
    assert gpu["name"]
    assert problem_report.collect_diagnostics()["torch"] == build


def test_sends_the_report_with_the_receiver_contract(report_server):
    diagnostics = {"app_version": "9.9"}
    report_id = problem_report.send_problem_report("  The note cuts off at the end  ", "a@b.co", diagnostics)
    assert report_id == "R-1"
    report = report_server.reports[0]
    assert report["description"] == "The note cuts off at the end"
    assert report["contact_email"] == "a@b.co"
    assert report["diagnostics"] == diagnostics
    assert report["app_version"] == project.read_version()
    assert json.loads(base64.b64decode(report["altcha"]))["solution"] == VECTORS["cases"]["sha256_cost_100"]["solution"]


def test_without_email_or_diagnostic_they_are_null(report_server):
    problem_report.send_problem_report("Enough description", "", None)
    assert report_server.reports[0]["contact_email"] is None
    assert report_server.reports[0]["diagnostics"] is None


@pytest.mark.parametrize(("status", "kind"), [
    (429, problem_report.KIND_RATE_LIMITED), (403, problem_report.KIND_CAPTCHA),
    (400, problem_report.KIND_REJECTED), (413, problem_report.KIND_REJECTED), (503, problem_report.KIND_SERVER),
])
def test_each_receiver_state_has_its_reason(report_server, status, kind):
    report_server.status = status
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.send_problem_report("Enough description")
    assert error.value.kind == kind


def test_without_a_connection_the_reason_is_offline(monkeypatch):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, f"http://127.0.0.1:{port}/api")
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.send_problem_report("Enough description")
    assert error.value.kind == problem_report.KIND_OFFLINE


def test_the_receiver_url_comes_from_the_variable_or_the_project(monkeypatch):
    monkeypatch.delenv(project.REPORTS_URL_VARIABLE, raising=False)
    assert project.reports_url() == project.DEFAULT_REPORTS_URL
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, "http://localhost:1/api/")
    assert project.reports_url() == "http://localhost:1/api"


def test_field_validation():
    assert not problem_report.is_description_valid("short")
    assert not problem_report.is_description_valid("   " + "x" * 5 + "   ")
    assert problem_report.is_description_valid("x" * 10)
    assert not problem_report.is_description_valid("x" * 5001)
    assert problem_report.is_valid_email("someone@example.com")
    assert not problem_report.is_valid_email("someone@example")
    assert not problem_report.is_valid_email("with space@example.com")


def test_the_issue_carries_title_and_body_and_the_diagnostic_only_if_it_fits():
    short = urlparse(problem_report.build_issue_url("Fails to open\nlos detalles", {"python": "3.12"}))
    assert short.geturl().startswith(f"{project.ISSUES_URL}/new?")
    query = parse_qs(short.query)
    assert query["title"] == ["Fails to open"]
    assert '"python": "3.12"' in query["body"][0]
    long_url = problem_report.build_issue_url("Fails to open", {"text": "x" * 8000})
    assert len(long_url) <= problem_report.ISSUE_URL_MAX_LENGTH
    assert "xxxx" not in long_url


def test_the_email_goes_to_the_project_contact():
    url = urlparse(problem_report.build_mailto_url("Fails to open"))
    assert url.scheme == "mailto"
    assert url.path == project.CONTACT_EMAIL
    assert parse_qs(url.query)["body"] == ["Fails to open"]


def test_anonymize_falls_back_to_the_home_name_when_the_system_has_no_user_entry(monkeypatch, tmp_path):
    def no_entry() -> str:
        raise KeyError("uid not found")

    monkeypatch.setattr(problem_report.getpass, "getuser", no_entry)
    monkeypatch.setattr(problem_report.Path, "home", classmethod(lambda cls: tmp_path / "lucia"))
    assert problem_report.anonymize("failed lucia in /srv/lucia/x") == "failed <user> in /srv/<user>/x"


def test_anonymize_ignores_the_case_of_the_home_on_windows(monkeypatch):
    monkeypatch.setattr(problem_report.sys, "platform", "win32")
    monkeypatch.setattr(problem_report.getpass, "getuser", lambda: "someone-else")
    monkeypatch.setattr(problem_report.Path, "home", classmethod(lambda cls: PureWindowsPath("C:\\Users\\Ana")))
    assert problem_report.anonymize("error en c:\\users\\ana\\work.json") == "error en ~\\work.json"
    # Qt and the POSIX-style paths of the app spell the same home with forward slashes.
    assert problem_report.anonymize("error en C:/Users/Ana/work.json") == "error en ~/work.json"


def test_an_incomplete_response_is_reported_as_a_network_error(monkeypatch):
    import http.client

    def cut(request, timeout):
        raise http.client.IncompleteRead(b"par")

    monkeypatch.setattr(problem_report.urllib.request, "urlopen", cut)
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.request_json("http://127.0.0.1:9/x")
    assert error.value.kind == problem_report.KIND_OFFLINE
