"""Reportar un problema (sin Qt): desafío ALTCHA v2 contra los vectores de altcha-lib, diagnóstico anónimo, errores del
receptor y URLs de issue y de correo."""
from __future__ import annotations

import base64
import json
import socket
from pathlib import Path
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
def test_la_resolucion_en_python_da_la_misma_solucion_que_altcha_lib(name):
    case = VECTORS["cases"][name]
    payload = json.loads(base64.b64decode(problem_report.solve_challenge(case["challenge"])))
    assert payload["challenge"] == case["challenge"]
    assert payload["solution"] == case["solution"]


def test_un_desafio_que_no_se_reconoce_es_un_error_de_captcha():
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.solve_challenge({"parameters": {"algorithm": "SHA-1"}})
    assert error.value.kind == problem_report.KIND_CAPTCHA


def test_el_diagnostico_no_trae_rutas_personales_ni_variables_de_entorno(monkeypatch):
    monkeypatch.setenv("ZAPADA_SECRETO_DE_PRUEBA", "valor-que-no-debe-salir")
    monkeypatch.setattr(problem_report, "read_gpu",
                        lambda: {"backend": "rocm", "name": "GPU de prueba", "driver": "1.2"})
    diagnostics = problem_report.collect_diagnostics()
    assert set(diagnostics) == {"app_version", "os", "python", "pyside6", "gpu", "torch", "engines"}
    assert diagnostics["gpu"] == {"backend": "rocm", "name": "GPU de prueba", "driver": "1.2"}
    assert set(diagnostics["engines"]) == set(problem_report.ENGINES)
    text = json.dumps(diagnostics)
    assert "valor-que-no-debe-salir" not in text
    assert str(Path.home()) not in text


def test_anonimiza_el_home_y_el_usuario(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/maria")))
    monkeypatch.setattr(problem_report.getpass, "getuser", lambda: "maria")
    text = "falló /home/maria/Documentos/obra.json de maria (maria2 no es ella)"
    assert problem_report.anonymize(text) == "falló ~/Documentos/obra.json de <usuario> (maria2 no es ella)"
    assert problem_report.anonymize_value({"a": ["/home/maria/x"], "n": 3}) == {"a": ["~/x"], "n": 3}


def test_sin_gpu_el_diagnostico_sigue_funcionando(monkeypatch):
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
def test_el_diagnostico_dice_el_backend_y_el_nombre_de_la_placa_de_cada_marca(
        monkeypatch, build, tool_output, expected_backend):
    monkeypatch.setattr(problem_report.device, "read_torch_build", lambda: build)
    monkeypatch.setattr(problem_report.device, "run_tool", lambda command: tool_output)
    gpu = problem_report.collect_diagnostics()["gpu"]
    assert gpu["backend"] == expected_backend
    assert gpu["name"]
    assert problem_report.collect_diagnostics()["torch"] == build


def test_envia_el_reporte_con_el_contrato_del_receptor(report_server):
    diagnostics = {"app_version": "9.9"}
    report_id = problem_report.send_problem_report("  La nota se corta al final  ", "a@b.co", diagnostics)
    assert report_id == "R-1"
    report = report_server.reports[0]
    assert report["description"] == "La nota se corta al final"
    assert report["contact_email"] == "a@b.co"
    assert report["diagnostics"] == diagnostics
    assert report["app_version"] == project.read_version()
    assert json.loads(base64.b64decode(report["altcha"]))["solution"] == VECTORS["cases"]["sha256_cost_100"]["solution"]


def test_sin_correo_ni_diagnostico_van_nulos(report_server):
    problem_report.send_problem_report("Descripción suficiente", "", None)
    assert report_server.reports[0]["contact_email"] is None
    assert report_server.reports[0]["diagnostics"] is None


@pytest.mark.parametrize(("status", "kind"), [
    (429, problem_report.KIND_RATE_LIMITED), (403, problem_report.KIND_CAPTCHA),
    (400, problem_report.KIND_REJECTED), (413, problem_report.KIND_REJECTED), (503, problem_report.KIND_SERVER),
])
def test_cada_estado_del_receptor_tiene_su_motivo(report_server, status, kind):
    report_server.status = status
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.send_problem_report("Descripción suficiente")
    assert error.value.kind == kind


def test_sin_conexion_el_motivo_es_offline(monkeypatch):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, f"http://127.0.0.1:{port}/api")
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.send_problem_report("Descripción suficiente")
    assert error.value.kind == problem_report.KIND_OFFLINE


def test_la_url_del_receptor_sale_de_la_variable_o_del_proyecto(monkeypatch):
    monkeypatch.delenv(project.REPORTS_URL_VARIABLE, raising=False)
    assert project.reports_url() == project.DEFAULT_REPORTS_URL
    monkeypatch.setenv(project.REPORTS_URL_VARIABLE, "http://localhost:1/api/")
    assert project.reports_url() == "http://localhost:1/api"


def test_validacion_de_campos():
    assert not problem_report.is_description_valid("corto")
    assert not problem_report.is_description_valid("   " + "x" * 5 + "   ")
    assert problem_report.is_description_valid("x" * 10)
    assert not problem_report.is_description_valid("x" * 5001)
    assert problem_report.is_valid_email("alguien@ejemplo.com")
    assert not problem_report.is_valid_email("alguien@ejemplo")
    assert not problem_report.is_valid_email("con espacio@ejemplo.com")


def test_el_issue_lleva_titulo_y_cuerpo_y_el_diagnostico_solo_si_cabe():
    short = urlparse(problem_report.build_issue_url("Falla al abrir\nlos detalles", {"python": "3.12"}))
    assert short.geturl().startswith(f"{project.ISSUES_URL}/new?")
    query = parse_qs(short.query)
    assert query["title"] == ["Falla al abrir"]
    assert '"python": "3.12"' in query["body"][0]
    long_url = problem_report.build_issue_url("Falla al abrir", {"texto": "x" * 8000})
    assert len(long_url) <= problem_report.ISSUE_URL_MAX_LENGTH
    assert "xxxx" not in long_url


def test_el_correo_va_al_contacto_del_proyecto():
    url = urlparse(problem_report.build_mailto_url("Falla al abrir"))
    assert url.scheme == "mailto"
    assert url.path == project.CONTACT_EMAIL
    assert parse_qs(url.query)["body"] == ["Falla al abrir"]


def test_anonymize_falls_back_to_the_home_name_when_the_system_has_no_user_entry(monkeypatch, tmp_path):
    def no_entry() -> str:
        raise KeyError("uid not found")

    monkeypatch.setattr(problem_report.getpass, "getuser", no_entry)
    monkeypatch.setattr(problem_report.Path, "home", classmethod(lambda cls: tmp_path / "lucia"))
    assert problem_report.anonymize("falló lucia en /srv/lucia/x") == "falló <usuario> en /srv/<usuario>/x"


def test_anonymize_ignores_the_case_of_the_home_on_windows(monkeypatch):
    monkeypatch.setattr(problem_report.sys, "platform", "win32")
    monkeypatch.setattr(problem_report.getpass, "getuser", lambda: "someone-else")
    monkeypatch.setattr(problem_report.Path, "home",
                        classmethod(lambda cls: type("Home", (),
                                                     {"name": "Ana", "__str__": lambda self: "C:\\Users\\Ana"})()))
    assert problem_report.anonymize("error en c:\\users\\ana\\obra.json") == "error en ~\\obra.json"


def test_an_incomplete_response_is_reported_as_a_network_error(monkeypatch):
    import http.client

    def cut(request, timeout):
        raise http.client.IncompleteRead(b"par")

    monkeypatch.setattr(problem_report.urllib.request, "urlopen", cut)
    with pytest.raises(problem_report.ReportError) as error:
        problem_report.request_json("http://127.0.0.1:9/x")
    assert error.value.kind == problem_report.KIND_OFFLINE
