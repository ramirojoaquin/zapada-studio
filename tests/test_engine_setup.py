"""Installing the AI engine of an installed app: manifests, the plan, the download from a local server, the install
with uv, the check, the fall back to CPU, the state and how the app and the engines see the packages."""
from __future__ import annotations

import hashlib
import http.server
import io
import itertools
import json
import os
import sys
import threading
import time
import zipfile
from functools import partial
from pathlib import Path

import pytest
from fake_interpreter import write_fake_interpreter

from zapada.errors import CodedError
from zapada.progress import PREFIX, ProgressReporter
from zapada.runtime import engine_environment, engine_setup, first_start_downloads, gpu_probe
from zapada.runtime.first_start_downloads import PendingDownload


def make_wheel(folder: Path, name: str, version: str, code: str) -> Path:
    """A tiny pure Python wheel with one module named like the package."""
    module = name.replace("-", "_")
    dist_info = f"{module}-{version}.dist-info"
    files = {f"{module}.py": code,
             f"{dist_info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
             f"{dist_info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    record = "".join(f"{path},,\n" for path in files) + f"{dist_info}/RECORD,,\n"
    path = folder / f"{module}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for file_name, content in {**files, f"{dist_info}/RECORD": record}.items():
            archive.writestr(file_name, content)
    return path


@pytest.fixture
def wheel_server(tmp_path):
    served = tmp_path / "served"
    served.mkdir()
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
    handler.log_message = lambda *arguments: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield served, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def write_manifest(folder: Path, variant: str, wheels: list[Path], base_url: str, gfx: dict[str, str] | None = None):
    entries = []
    for wheel in wheels:
        module, version = wheel.name.split("-")[:2]
        name = module.replace("_", "-")
        entry = {"name": name, "version": version, "filename": wheel.name, "url": f"{base_url}/{wheel.name}",
                 "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(), "size": wheel.stat().st_size}
        if gfx and name in gfx:
            entry["gfx"] = gfx[name]
        entries.append(entry)
    # The manifests are those of the running system: the app reads the ones of the system it runs on.
    platform = engine_setup.platform_key()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{platform}-{variant}.json").write_text(json.dumps(
        {"format": 1, "platform": platform, "variant": variant, "wheels": entries}), encoding="utf-8")


@pytest.fixture
def installed_app(tmp_path, monkeypatch, wheel_server):
    served, base_url = wheel_server
    gpu = make_wheel(served, "engine-gpu", "1.0", "DEVICE = 'gpu'\n")
    cpu = make_wheel(served, "engine-cpu", "1.0", "DEVICE = 'cpu'\n")
    common = make_wheel(served, "engine-common", "2.0", "VALUE = 42\n")
    manifests = tmp_path / "manifests"
    write_manifest(manifests, "cuda", [gpu, common], base_url)
    write_manifest(manifests, "cpu", [cpu, common], base_url)
    monkeypatch.setenv(engine_setup.MANIFEST_VARIABLE, str(manifests))
    monkeypatch.setenv("ZAPADA_ENGINES_DIR", str(tmp_path / "engines"))
    monkeypatch.setattr(first_start_downloads, "pending_downloads", lambda *arguments, **keywords: [])
    return tmp_path / "engines"


def cuda_selection():
    return gpu_probe.Selection("cuda", "NVIDIA GeForce RTX 3070", "620.73")


def progress_events(output: str) -> list[dict]:
    return [json.loads(line.removeprefix(PREFIX)) for line in output.splitlines() if line.startswith(PREFIX)]


def test_a_manifest_filters_the_rocm_families(tmp_path, wheel_server):
    served, base_url = wheel_server
    wheels = [make_wheel(served, name, "7.14", "") for name in ("rocm-sdk-core", "rocm-device-a", "rocm-device-b")]
    write_manifest(tmp_path, "rocm", wheels, base_url, {"rocm-device-a": "gfx1100", "rocm-device-b": "gfx1201"})
    manifest = engine_setup.manifest_for("rocm", tmp_path)
    assert manifest.gfx_families == {"gfx1100", "gfx1201"}
    assert [wheel.name for wheel in manifest.wheels_for("gfx1100")] == ["rocm-sdk-core", "rocm-device-a"]


@pytest.mark.parametrize("gfx, expected", [
    ("gfx1101", ["torch", "amd-torch-device-gfx1101", "amd-torch-device-gfx110x", "rocm-sdk-device-gfx1101"]),
    ("gfx1201", ["torch", "amd-torch-device-gfx1201", "amd-torch-device-gfx12-0"]),
    ("gfx1151", ["torch", "amd-torch-device-gfx115x"]),
])
def test_the_family_wheels_include_the_group_of_the_family(tmp_path, gfx, expected):
    families = {"amd-torch-device-gfx1101": "gfx1101", "amd-torch-device-gfx110x": "gfx110x",
                "rocm-sdk-device-gfx1101": "gfx1101", "amd-torch-device-gfx1201": "gfx1201",
                "amd-torch-device-gfx12-0": "gfx12-0", "amd-torch-device-gfx115x": "gfx115x"}
    wheels = [make_wheel(tmp_path, name, "1.0", "") for name in ("torch", *families)]
    write_manifest(tmp_path, "rocm", wheels, "https://example.invalid", families)
    manifest = engine_setup.manifest_for("rocm", tmp_path)
    assert manifest.gfx_families == {"gfx1101", "gfx1201"}
    assert [wheel.name for wheel in manifest.wheels_for(gfx)] == expected
    assert [wheel.name for wheel in manifest.wheels_for("")] == ["torch"]


def test_a_windows_plan_asks_the_probe_with_the_windows_rocm_families(installed_app, tmp_path):
    manifests = tmp_path / "manifests"
    entries = [{"name": name, "version": "1.0", "filename": f"{name}.whl", "url": f"https://example.invalid/{name}.whl",
                "sha256": "0" * 64, "size": 10, **({"gfx": gfx} if gfx else {})}
               for name, gfx in (("torch", ""), ("amd-torch-device-gfx1100", "gfx1100"),
                                 ("amd-torch-device-gfx110x", "gfx110x"), ("amd-torch-device-gfx1201", "gfx1201"))]
    (manifests / "win32-rocm.json").write_text(json.dumps(
        {"format": 1, "platform": "win32", "variant": "rocm", "wheels": entries}), encoding="utf-8")
    asked = {}

    def probe(system=None, rocm_families=()):
        asked.update(system=system, families=rocm_families)
        return gpu_probe.Selection("rocm", "AMD Radeon RX 7900 XTX", "32.0.21025.1024", "gfx1100")

    plan = engine_setup.make_plan(probe=probe, platform="win32")
    assert asked == {"system": "win32", "families": {"gfx1100", "gfx1201"}}
    assert plan.manifest.platform == "win32"
    assert [wheel.name for wheel in plan.wheels] == ["torch", "amd-torch-device-gfx1100", "amd-torch-device-gfx110x"]
    assert plan.to_payload()["gfx"] == "gfx1100"


def test_an_unreadable_manifest_has_its_code(tmp_path):
    (tmp_path / "linux-cpu.json").write_text("{", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        engine_setup.manifest_for("cpu", tmp_path, "linux")
    assert error.value.info.code == "engine-manifest-unreadable"


def test_the_plan_adds_up_download_and_install_and_asks_the_probe_with_the_rocm_families(installed_app):
    asked = {}

    def probe(system=None, rocm_families=()):
        asked["families"] = rocm_families
        return cuda_selection()

    plan = engine_setup.make_plan(probe=probe)
    assert asked["families"] == set()
    assert plan.selection.variant == "cuda" and [wheel.name for wheel in plan.wheels] == ["engine-gpu", "engine-common"]
    assert plan.download_bytes == sum(wheel.size for wheel in plan.wheels)
    assert plan.installed_bytes == int(plan.download_bytes * engine_setup.INSTALLED_PER_DOWNLOADED)
    assert plan.has_space and plan.to_payload()["gpu_name"] == "NVIDIA GeForce RTX 3070"


def test_only_an_installed_app_without_a_complete_engine_needs_the_setup(installed_app, monkeypatch):
    assert engine_setup.needs_setup()
    monkeypatch.delenv(engine_setup.MANIFEST_VARIABLE)
    assert not engine_setup.needs_setup()


def test_the_engine_installs_checks_and_is_importable(installed_app, monkeypatch, capsys):
    checks = []

    def check(site_packages, variant, environ=None, on_event=None):
        checks.append(variant)
        return {"ok": True, "device": "cuda", "detail": ""}

    monkeypatch.setattr(engine_setup, "check_engine", check)
    monkeypatch.setattr(sys, "path", list(sys.path))
    plan = engine_setup.make_plan(cuda_selection())
    state = engine_setup.install_engines(plan)
    assert state["status"] == "installed" and state["variant"] == "cuda" and state["device"] == "cuda"
    assert engine_setup.read_state()["manifest_sha256"] == plan.manifest.sha256
    assert checks == ["cuda"]
    site_packages = installed_app / "site-packages"
    assert (site_packages / "engine_gpu.py").is_file() and (site_packages / "engine_common.py").is_file()
    assert not (installed_app / "wheels").exists() and not (installed_app / "site-packages.partial").exists()
    assert str(site_packages) in sys.path
    assert engine_environment.append_engine_path("a").split(os.pathsep) == ["a", str(site_packages)]
    assert not engine_setup.needs_setup()
    events = progress_events(capsys.readouterr().out)
    assert [event["step"] for event in events if event["event"] == "done"] == [
        "download-engine", "install-engine", "check-engine", "download-models"]


def test_a_gpu_that_does_not_answer_falls_back_to_the_cpu_engine(installed_app, monkeypatch, capsys):
    def check(site_packages, variant, environ=None, on_event=None):
        if variant == "cuda":
            return {"ok": False, "device": "", "detail": "CUDA driver too old"}
        return {"ok": True, "device": "cpu", "detail": ""}

    monkeypatch.setattr(engine_setup, "check_engine", check)
    monkeypatch.setattr(sys, "path", list(sys.path))
    state = engine_setup.install_engines(engine_setup.make_plan(cuda_selection()))
    assert (state["variant"], state["fallback_reason"]) == ("cpu", "check-failed")
    assert state["fallback_detail"] == "CUDA driver too old" and state["gpu_name"] == "NVIDIA GeForce RTX 3070"
    site_packages = installed_app / "site-packages"
    assert (site_packages / "engine_cpu.py").is_file() and not (site_packages / "engine_gpu.py").exists()


def test_a_cpu_engine_that_fails_its_check_fails_the_step(installed_app, monkeypatch, capsys):
    monkeypatch.setattr(engine_setup, "check_engine",
                        lambda site_packages, variant, environ=None, on_event=None: {
                            "ok": False, "device": "", "detail": "broken"})
    with pytest.raises(CodedError) as error:
        engine_setup.install_engines(engine_setup.make_plan(gpu_probe.Selection("cpu")))
    assert error.value.info.code == "engine-check-failed"
    assert engine_setup.read_state()["status"] == "incomplete"
    failed = [event for event in progress_events(capsys.readouterr().out) if event["event"] == "fail"]
    assert failed[0]["step"] == "check-engine" and failed[0]["error"]["code"] == "engine-check-failed"


def test_without_disk_space_nothing_starts(installed_app, monkeypatch):
    plan = engine_setup.make_plan(cuda_selection())
    tight = engine_setup.Plan(**{**plan.__dict__, "free_bytes": 10})
    with pytest.raises(CodedError) as error:
        engine_setup.install_engines(tight)
    assert error.value.info.code == "engine-no-space"
    assert not (installed_app / "wheels").exists()


def test_check_engines_computes_on_the_cpu_and_reports_missing_modules():
    pytest.importorskip("torch")
    assert engine_setup.check_current_process("cpu", ["json"]) == {"ok": True, "device": "cpu", "detail": ""}
    failed = engine_setup.check_current_process("cpu", ["module_that_does_not_exist"])
    assert not failed["ok"] and "module_that_does_not_exist" in failed["detail"]


def test_check_engines_prints_one_report_line(monkeypatch, capsys):
    monkeypatch.setattr(engine_setup, "check_current_process",
                        lambda variant, modules, reporter: {"ok": variant == "cpu", "device": "cpu", "detail": ""})
    assert engine_setup.run_check_engines(["--variant", "cpu"]) == 0
    assert engine_setup.run_check_engines(["--variant", "cuda"]) == 1
    reports = [line for line in capsys.readouterr().out.splitlines() if line.startswith(engine_setup.CHECK_PREFIX)]
    assert len(reports) == 2 and json.loads(reports[0].split(" ", 1)[1])["ok"]


def test_the_check_reads_the_report_of_a_new_process(tmp_path, monkeypatch):
    check = tmp_path / "fake_check.py"
    report = engine_setup.CHECK_PREFIX + json.dumps({"ok": True, "device": "cpu", "detail": ""})
    check.write_text(f"print('noise')\nprint({report!r})\n", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(write_fake_interpreter(tmp_path, check)))
    assert engine_setup.check_engine(tmp_path, "cpu")["ok"]
    check.write_text("import sys\nprint('Traceback: no torch', file=sys.stderr)\nsys.exit(1)\n", encoding="utf-8")
    assert engine_setup.check_engine(tmp_path, "cpu") == {"ok": False, "device": "", "detail": "Traceback: no torch"}


def test_the_download_steps_say_which_files_are_in_flight(installed_app, monkeypatch, capsys):
    monkeypatch.setattr(engine_setup, "check_engine", lambda *arguments, **keywords: {"ok": True, "device": "cuda",
                                                                                       "detail": ""})
    monkeypatch.setattr(sys, "path", list(sys.path))
    engine_setup.install_engines(engine_setup.make_plan(cuda_selection()))
    subjects = [event for event in progress_events(capsys.readouterr().out) if event["event"] == "subject"
                and event["kind"] == "downloads"]
    assert subjects and all(event["step"] == "download-engine" for event in subjects)
    assert {item for event in subjects for item in event["items"]} == {"engine_gpu-1.0-py3-none-any.whl",
                                                                         "engine_common-2.0-py3-none-any.whl"}


def test_a_second_installer_waits_for_the_lock_and_leaves_when_the_first_finished(installed_app, capsys):
    with engine_setup.install_lock() as has_waited:
        assert not has_waited
        released = threading.Event()
        outcome = []

        def second():
            with engine_setup.install_lock() as waited:
                outcome.append(waited)
            released.set()

        threading.Thread(target=second, daemon=True).start()
        assert not released.wait(0.5)
    assert released.wait(10) and outcome == [True]
    assert "waiting" in capsys.readouterr().out


def test_a_new_manifest_updates_only_the_wheels_that_changed(installed_app, wheel_server, monkeypatch, capsys):
    served, base_url = wheel_server
    monkeypatch.setattr(engine_setup, "check_engine", lambda *arguments, **keywords: {"ok": True, "device": "cuda",
                                                                                       "detail": ""})
    monkeypatch.setattr(sys, "path", list(sys.path))
    engine_setup.install_engines(engine_setup.make_plan(cuda_selection()))
    site_packages = installed_app / "site-packages"
    kept_inode = (site_packages / "engine_gpu.py").stat().st_ino
    capsys.readouterr()
    gpu = served / "engine_gpu-1.0-py3-none-any.whl"
    common = make_wheel(served, "engine-common", "2.1", "VALUE = 43\n")
    extra = make_wheel(served, "engine-extra", "1.0", "EXTRA = True\n")
    write_manifest(installed_app.parent / "manifests", "cuda", [gpu, common, extra], base_url)
    assert engine_setup.needs_setup()
    plan = engine_setup.make_plan(cuda_selection())
    assert plan.is_update and plan.delta.remove == ("engine-common",)
    assert plan.download_bytes == common.stat().st_size + extra.stat().st_size
    state = engine_setup.install_engines(plan)
    subjects = [event for event in progress_events(capsys.readouterr().out) if event["event"] == "subject"
                and event["kind"] == "downloads"]
    assert {item for event in subjects for item in event["items"]} == {common.name, extra.name}
    assert (site_packages / "engine_common.py").read_text(encoding="utf-8") == "VALUE = 43\n"
    # The unchanged wheel is the same file: hard-linked into the copy, never installed again.
    assert (site_packages / "engine_gpu.py").stat().st_ino == kept_inode
    assert (site_packages / "engine_extra.py").is_file()
    assert sorted(path.name for path in site_packages.glob("*.dist-info")) == [
        "engine_common-2.1.dist-info", "engine_extra-1.0.dist-info", "engine_gpu-1.0.dist-info"]
    assert sorted(path.name for path in installed_app.iterdir()) == ["site-packages", "state.json"]
    assert [entry["filename"] for entry in state["wheels"]] == [gpu.name, common.name, extra.name]
    assert not engine_setup.needs_setup()


def test_a_card_that_stops_answering_falls_back_downloading_only_the_cpu_wheels(installed_app, monkeypatch, capsys):
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(engine_setup, "check_engine", lambda *arguments, **keywords: {"ok": True, "device": "cuda",
                                                                                       "detail": ""})
    engine_setup.install_engines(engine_setup.make_plan(cuda_selection()))
    monkeypatch.setattr(engine_setup, "check_engine", lambda site_packages, variant, environ=None, on_event=None: {
        "ok": variant == "cpu", "device": variant, "detail": "" if variant == "cpu" else "no device"})
    state = engine_setup.read_state()
    engine_setup.write_state({**state, "manifest_sha256": "an older manifest", "status": "incomplete"})
    capsys.readouterr()
    state = engine_setup.install_engines(engine_setup.make_plan(cuda_selection()))
    downloaded = {item for event in progress_events(capsys.readouterr().out) if event["event"] == "subject"
                  and event["kind"] == "downloads" for item in event["items"]}
    assert downloaded == {"engine_cpu-1.0-py3-none-any.whl"}
    assert (state["variant"], state["fallback_reason"]) == ("cpu", "check-failed")
    site_packages = installed_app / "site-packages"
    assert (site_packages / "engine_cpu.py").is_file() and not (site_packages / "engine_gpu.py").exists()
    assert [entry["filename"] for entry in state["wheels"]] == ["engine_cpu-1.0-py3-none-any.whl",
                                                                "engine_common-2.0-py3-none-any.whl"]


def test_the_subject_names_are_the_files_without_their_kind():
    assert engine_setup.subject_file_names(["model:torch.whl", "sound:piano.sf2", "plain.bin"]) == [
        "torch.whl", "piano.sf2", "plain.bin"]


def test_the_models_download_starts_the_largest_file_first(monkeypatch):
    started: list[str] = []

    def fake_download_all(items, on_bytes, on_active=None):
        started.extend(item.name for item in items)
        return []

    monkeypatch.setattr(first_start_downloads, "download_all", fake_download_all)
    downloads = [PendingDownload("model", name, size, lambda on_bytes: None)
                 for name, size in (("small", 10), ("big", 300), ("middle", 100))]
    engine_setup.download_set(downloads, ProgressReporter(stream=io.StringIO()))
    assert started == ["big", "middle", "small"]


def test_the_check_streams_its_progress_and_does_not_mistake_it_for_the_report(tmp_path, monkeypatch):
    progress = [{"event": "start", "step": "check-engine"},
                {"event": "phase", "step": "check-engine", "phase": "loading-torch", "detail": {}},
                {"event": "subject", "step": "check-engine", "kind": "modules", "items": ["torch"]},
                {"event": "progress", "step": "check-engine", "done": 0, "total": 2, "unit": "modules", "rate": None,
                 "remaining": None}]
    lines = "".join(f"print({PREFIX + json.dumps(event)!r})\n" for event in progress)
    report = engine_setup.CHECK_PREFIX + json.dumps({"ok": True, "device": "cpu", "detail": ""})
    check = tmp_path / "fake_check.py"
    check.write_text(f"print('noise')\n{lines}print({report!r})\n", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(write_fake_interpreter(tmp_path, check)))
    received = []
    assert engine_setup.check_engine(tmp_path, "cpu", on_event=received.append)["ok"]
    assert [event["event"] for event in received] == ["phase", "subject", "progress"]


def test_a_check_that_takes_too_long_is_stopped_with_the_processes_it_started(tmp_path, monkeypatch):
    """The check and a process it started, which holds the output open: both are stopped at the timeout, so the
    report comes at once and not when that process ends on its own."""
    check = tmp_path / "fake_check.py"
    check.write_text("import subprocess, sys, time\n"
                     "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                     "time.sleep(60)\n", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(write_fake_interpreter(tmp_path, check)))
    monkeypatch.setattr(engine_setup, "CHECK_TIMEOUT_SECONDS", 1)
    started = time.monotonic()
    report = engine_setup.check_engine(tmp_path, "cpu")
    assert not report["ok"] and "took more than 1 s" in report["detail"]
    assert time.monotonic() - started < 30


def test_the_check_tells_what_it_loads_and_how_many_modules_are_in():
    pytest.importorskip("torch")
    stream = io.StringIO()
    ticks = itertools.count()
    reporter = ProgressReporter(stream, clock=lambda: float(next(ticks)))
    reporter.start("check-engine")
    assert engine_setup.check_current_process("cpu", ["json", "csv"], reporter)["ok"]
    events = progress_events(stream.getvalue())
    phases = [(event["phase"], event["detail"]) for event in events if event["event"] == "phase"]
    assert phases == [("loading-torch", {}), ("testing-device", {"device": "cpu"})]
    assert [event["items"] for event in events if event["event"] == "subject"] == [["json"], ["csv"]]
    assert [(event["done"], event["total"], event["unit"]) for event in events if event["event"] == "progress"] == [
        (0, 2, "modules"), (1, 2, "modules")]


def test_an_update_tells_the_files_it_links_the_packages_it_removes_and_installs_and_the_swap(
        installed_app, wheel_server, monkeypatch, capsys):
    served, base_url = wheel_server
    monkeypatch.setattr(engine_setup, "check_engine", lambda *arguments, **keywords: {"ok": True, "device": "cuda",
                                                                                       "detail": ""})
    monkeypatch.setattr(sys, "path", list(sys.path))
    engine_setup.install_engines(engine_setup.make_plan(cuda_selection()))
    gpu = served / "engine_gpu-1.0-py3-none-any.whl"
    common = make_wheel(served, "engine-common", "2.1", "VALUE = 43\n")
    write_manifest(installed_app.parent / "manifests", "cuda", [gpu, common], base_url)
    capsys.readouterr()
    plan = engine_setup.make_plan(cuda_selection())
    assert [step.id for step in engine_setup.planned_steps(plan)] == [
        "download-engine", "prepare-engine", "install-engine", "check-engine", "download-models"]
    engine_setup.install_engines(plan)
    events = progress_events(capsys.readouterr().out)
    trail = [(event["step"], event.get("phase") or event.get("kind") or event.get("unit") or event["event"])
             for event in events if event["event"] not in ("plan", "device")]
    assert trail[trail.index(("prepare-engine", "start")):] == [
        ("prepare-engine", "start"), ("prepare-engine", "files"), ("prepare-engine", "files"),
        ("prepare-engine", "removing-packages"), ("prepare-engine", "done"), ("install-engine", "start"),
        ("install-engine", "packages"), ("install-engine", "packages"), ("install-engine", "packages"),
        ("install-engine", "swapping-engine"), ("install-engine", "done"), ("check-engine", "start"),
        ("check-engine", "done"), ("download-models", "start"), ("download-models", "done")]
    removing = next(event for event in events if event.get("phase") == "removing-packages")
    assert removing["detail"] == {"count": 1, "names": "engine-common"}


def test_a_fresh_install_has_no_prepare_step_and_a_fall_back_tells_the_job(installed_app, monkeypatch, capsys):
    def check(site_packages, variant, environ=None, on_event=None):
        return {"ok": variant == "cpu", "device": variant, "detail": "" if variant == "cpu" else "no device"}

    monkeypatch.setattr(engine_setup, "check_engine", check)
    monkeypatch.setattr(sys, "path", list(sys.path))
    plan = engine_setup.make_plan(cuda_selection())
    assert "prepare-engine" not in [step.id for step in engine_setup.planned_steps(plan)]
    engine_setup.install_engines(plan)
    events = progress_events(capsys.readouterr().out)
    milestones = [event["milestone"] for event in events if event["event"] == "ready"]
    assert milestones == [engine_setup.CPU_FALLBACK_MILESTONE]
