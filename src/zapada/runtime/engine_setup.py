"""Installs the AI engine of an installed app: PyTorch for the machine's GPU and the engines' own packages, plus the
2 separation models every work uses. It is what the first start window queues (`install-engines`).

1. Plan: `gpu_probe` picks the variant, its manifest (`<bundle>/share/engines/<system>-<variant>.json`, built by
   scripts/build-engine-manifests.py) lists the wheels (for ROCm only the GPU family's one), and the plan adds up what
   is still to download, what it takes installed and the free space. Without room for both it does not start.
2. Download the wheels to `<engines>/wheels` with the models downloader (ranges over several connections, a `.part`
   that resumes, sha256 before keeping a file), several files at a time.
3. Install them with the embedded uv into `<engines>/site-packages.partial` (`--target`, no index, no network, no
   dependencies: the manifest is the full list) and only then swap it with `site-packages`.
4. Check it in a new process (`check-engines`: torch computes on the device and every engine's modules import).
   If the GPU does not answer, the CPU manifest is installed instead (only its torch wheels are new) and the state
   says why.
5. Download the BS-Roformer SW and karaoke models, then delete the wheels.

`<engines>/state.json` records the result; an interrupted install leaves `incomplete` and the next start runs it
again (every step is idempotent). Progress goes out with the zapada.progress protocol. Format in docs/formats.md.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.files import write_json_atomically
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import bundle, engine_environment, gpu_probe, locations, model_downloads
from zapada.runtime.model_downloads import ModelFile
from zapada.runtime.processes import console_interpreter, hidden_window_options

STATE_FILE = "state.json"
WHEELS_FOLDER = "wheels"
MANIFEST_VARIABLE = "ZAPADA_ENGINE_MANIFESTS"
STATE_VERSION = 1
INSTALLED = "installed"
INCOMPLETE = "incomplete"
# Measured on Linux with NVIDIA: 3.77 GB of wheels take 7.0 GB installed.
INSTALLED_PER_DOWNLOADED = 1.9
FREE_SPACE_MARGIN_BYTES = 512 << 20
PARALLEL_FILES = 4
CHECK_TIMEOUT_SECONDS = 600
FIRST_START_MODELS = ("bs-roformer-sw", "bs-roformer-karaoke")
CHECK_PREFIX = "@@zapada-engine-check "

DOWNLOAD_STEP = "download-engine"
INSTALL_STEP = "install-engine"
CHECK_STEP = "check-engine"
MODELS_STEP = "download-models"
STEPS = (PlannedStep(DOWNLOAD_STEP, 0.55), PlannedStep(INSTALL_STEP, 0.2), PlannedStep(CHECK_STEP, 0.05),
         PlannedStep(MODELS_STEP, 0.2))


@dataclass(frozen=True)
class EngineWheel:
    name: str
    version: str
    filename: str
    url: str
    sha256: str
    size: int
    gfx: str = ""

    def model_file(self) -> ModelFile:
        return ModelFile(self.filename, self.sha256, self.size, (self.url,))


@dataclass(frozen=True)
class Manifest:
    platform: str
    variant: str
    wheels: tuple[EngineWheel, ...]
    sha256: str

    def wheels_for(self, gfx: str) -> list[EngineWheel]:
        """Every wheel, except the ROCm GPU family wheels of other families."""
        return [wheel for wheel in self.wheels if not wheel.gfx or wheel.gfx == gfx]

    @property
    def gfx_families(self) -> set[str]:
        return {wheel.gfx for wheel in self.wheels if wheel.gfx}


@dataclass(frozen=True)
class Plan:
    """What the install of `selection` takes: the wheels and models still to download, the space they need and the
    space there is."""

    selection: gpu_probe.Selection
    manifest: Manifest
    wheels: list[EngineWheel]
    models: list[ModelFile]
    download_bytes: int
    installed_bytes: int
    free_bytes: int
    pending: list[ModelFile] = field(default_factory=list)

    @property
    def needed_bytes(self) -> int:
        return self.download_bytes + self.installed_bytes + FREE_SPACE_MARGIN_BYTES

    @property
    def has_space(self) -> bool:
        return self.free_bytes >= self.needed_bytes

    def to_payload(self) -> dict:
        return {**self.selection.to_payload(), "download_bytes": self.download_bytes,
                "installed_bytes": self.installed_bytes, "free_bytes": self.free_bytes, "has_space": self.has_space}


def platform_key(platform: str | None = None) -> str:
    return bundle.platform_key(platform)


def manifests_dir(environ: Mapping[str, str] | None = None) -> Path | None:
    """Where the manifests are: MANIFEST_VARIABLE (tests and development), or the bundle's `share/engines`."""
    configured = (os.environ if environ is None else environ).get(MANIFEST_VARIABLE)
    return Path(configured) if configured else bundle.engine_manifests_dir(dict(os.environ if environ is None
                                                                                  else environ))


def load_manifest(path: Path) -> Manifest:
    try:
        content = path.read_bytes()
        document = json.loads(content)
        wheels = tuple(EngineWheel(item["name"], item["version"], item["filename"], item["url"], item["sha256"],
                                   int(item["size"]), item.get("gfx", "")) for item in document["wheels"])
        return Manifest(document["platform"], document["variant"], wheels, hashlib.sha256(content).hexdigest())
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("engine-manifest-unreadable", str(error), path=str(path)) from error


def manifest_for(variant: str, folder: Path, platform: str | None = None) -> Manifest:
    return load_manifest(folder / f"{platform_key(platform)}-{variant}.json")


def state_path(environ: Mapping[str, str] | None = None) -> Path:
    return locations.engines_dir(environ) / STATE_FILE


def read_state(environ: Mapping[str, str] | None = None) -> dict | None:
    try:
        state = json.loads(state_path(environ).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def write_state(state: dict, environ: Mapping[str, str] | None = None) -> None:
    path = state_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomically(path, {"version": STATE_VERSION, **state})


def needs_setup(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the first start window has to install the engine: only in an installed app with manifests, and only
    while there is no complete install of the manifest it brings (a new app version may bring a new one)."""
    folder = manifests_dir(environ)
    if folder is None or not folder.is_dir():
        return False
    state = read_state(environ)
    if state is None or state.get("status") != INSTALLED or engine_environment.installed_site_packages(environ) is None:
        return True
    try:
        current = manifest_for(state["variant"], folder)
    except (KeyError, CodedError):
        return True
    return current.sha256 != state.get("manifest_sha256")


def wheels_dir(environ: Mapping[str, str] | None = None) -> Path:
    return locations.engines_dir(environ) / WHEELS_FOLDER


def make_plan(selection: gpu_probe.Selection | None = None, environ: Mapping[str, str] | None = None,
              platform: str | None = None, probe: Callable[..., gpu_probe.Selection] = gpu_probe.select_engine) -> Plan:
    """The plan for this machine (or for `selection`): reads the ROCm manifest first, because the probe needs to know
    which AMD families have a wheel."""
    folder = manifests_dir(environ)
    if folder is None:
        raise CodedError("engine-manifest-unreadable", "this app brings no AI engine manifests", path="")
    if selection is None:
        rocm = folder / f"{platform_key(platform)}-{gpu_probe.ROCM}.json"
        families = load_manifest(rocm).gfx_families if rocm.is_file() else set()
        selection = probe(system=platform, rocm_families=families)
    manifest = manifest_for(selection.variant, folder, platform)
    wheels = manifest.wheels_for(selection.gfx)
    models = model_downloads.model_files(*FIRST_START_MODELS)
    pending_wheels = model_downloads.missing_model_files(wheels_dir(environ), [wheel.model_file() for wheel in wheels])
    pending_models = model_downloads.missing_model_files(locations.models_dir(environ), models)
    pending = [*pending_wheels, *pending_models]
    engines_folder = locations.engines_dir(environ)
    existing = next(folder for folder in (engines_folder, *engines_folder.parents) if folder.exists())
    return Plan(selection, manifest, wheels, models, sum(item.size for item in pending),
                int(sum(wheel.size for wheel in wheels) * INSTALLED_PER_DOWNLOADED),
                shutil.disk_usage(existing).free, pending)


def download_files(files: Sequence[ModelFile], directory: Path, on_bytes: Callable[[int], None]) -> None:
    """Downloads files PARALLEL_FILES at a time (each large one over several connections); `on_bytes` gets the total
    downloaded so far."""
    lock = threading.Lock()
    progress = dict.fromkeys((model_file.name for model_file in files), 0)

    def download(model_file: ModelFile) -> None:
        def report(done: int, _total: int) -> None:
            with lock:
                progress[model_file.name] = done
                total = sum(progress.values())
            on_bytes(total)

        model_downloads.download_model_file(model_file, directory, report)
        report(model_file.size, model_file.size)

    with ThreadPoolExecutor(PARALLEL_FILES) as pool:
        list(pool.map(download, files))


def find_uv() -> Path:
    """The uv the installer brings (bin is on PATH in an installed app) or the developer's one."""
    found = shutil.which("uv")
    if found is None:
        raise CodedError("engine-install-failed", "uv is missing", tool="uv")
    return Path(found)


def install_wheels(wheel_files: Sequence[Path], target: Path, environ: Mapping[str, str] | None = None) -> None:
    """Installs the wheels into a new `target` folder with uv: no index, no network, no cache (the wheels are already
    verified and a cache would double the disk used), no dependency resolution (the manifest is the full list)."""
    shutil.rmtree(target, ignore_errors=True)
    command = [str(find_uv()), "pip", "install", "--python", console_interpreter(), "--target", str(target),
               "--no-deps", "--offline", "--no-index", "--no-cache", "--compile-bytecode", "--link-mode", "copy",
               "--quiet", *map(str, wheel_files)]
    result = subprocess.run(command, capture_output=True, text=True, check=False,
                            env=dict(os.environ if environ is None else environ), **hidden_window_options())
    if result.returncode != 0:
        raise CodedError("engine-install-failed", (result.stderr or result.stdout).strip()[-2000:], tool="uv")


def check_engine(site_packages: Path, variant: str, environ: Mapping[str, str] | None = None) -> dict:
    """Runs check-engines in a new process with the new packages and returns its report ({"ok", "device",
    "detail"}). A process that does not report counts as a failure with its last output."""
    environment = dict(os.environ if environ is None else environ)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(filter(None, (existing, str(site_packages))))
    command = [console_interpreter(), "-m", "zapada", "check-engines", "--variant", variant]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False, env=environment,
                                timeout=CHECK_TIMEOUT_SECONDS, **hidden_window_options())
    except subprocess.TimeoutExpired:
        return {"ok": False, "device": "", "detail": f"check-engines took more than {CHECK_TIMEOUT_SECONDS} s"}
    for line in reversed(result.stdout.splitlines()):
        if line.startswith(CHECK_PREFIX):
            return json.loads(line.removeprefix(CHECK_PREFIX))
    return {"ok": False, "device": "", "detail": (result.stderr or result.stdout).strip()[-2000:]}


def install_variant(plan: Plan, reporter: ProgressReporter, must_pass: bool,
                    environ: Mapping[str, str] | None = None) -> dict:
    """Downloads and installs the wheels of the plan and checks them; returns the check report. With `must_pass` a
    failed check fails the step instead (there is nothing left to fall back to)."""
    engines_folder = locations.engines_dir(environ)
    files = [wheel.model_file() for wheel in plan.wheels]
    with reporter.step(DOWNLOAD_STEP):
        pending = model_downloads.missing_model_files(wheels_dir(environ), files)
        total = sum(model_file.size for model_file in pending)
        download_files(pending, wheels_dir(environ), lambda done: reporter.update(DOWNLOAD_STEP, done, total, "bytes"))
    with reporter.step(INSTALL_STEP):
        partial = engines_folder / f"{engine_environment.SITE_PACKAGES}.partial"
        install_wheels([wheels_dir(environ) / model_file.name for model_file in files], partial, environ)
        target = engine_environment.engine_site_packages(environ)
        shutil.rmtree(target, ignore_errors=True)
        partial.replace(target)
    with reporter.step(CHECK_STEP):
        report = check_engine(target, plan.selection.variant, environ)
        if must_pass and not report.get("ok"):
            raise CodedError("engine-check-failed", str(report.get("detail", ""))[-2000:])
    return report


def install_engines(plan: Plan, reporter: ProgressReporter | None = None, environ: Mapping[str, str] | None = None,
                    make_cpu_plan: Callable[[], Plan] | None = None) -> dict:
    """Runs the plan (see the module docstring) and returns the state it wrote."""
    reporter = reporter or ProgressReporter()
    reporter.plan(list(STEPS))
    if not plan.has_space:
        error = CodedError("engine-no-space", path=str(locations.engines_dir(environ)),
                           needed_mb=plan.needed_bytes >> 20, free_mb=plan.free_bytes >> 20)
        reporter.fail(DOWNLOAD_STEP, error.info)
        raise error
    selection = plan.selection
    base_state = {"variant": selection.variant, "backend": selection.backend, "gpu_name": selection.gpu_name,
                  "driver": selection.driver, "gfx": selection.gfx, "fallback_reason": selection.fallback_reason,
                  "fallback_detail": "", "manifest_sha256": plan.manifest.sha256, "python": "3.12"}
    write_state({**base_state, "status": INCOMPLETE}, environ)
    is_cpu = selection.variant == gpu_probe.CPU
    report = install_variant(plan, reporter, is_cpu, environ)
    if not report.get("ok"):
        cpu_plan = make_cpu_plan() if make_cpu_plan is not None else make_plan(
            gpu_probe.Selection(gpu_probe.CPU, selection.gpu_name, selection.driver), environ)
        base_state.update({"variant": gpu_probe.CPU, "backend": gpu_probe.CPU, "fallback_reason": "check-failed",
                           "fallback_detail": str(report.get("detail", ""))[-500:],
                           "manifest_sha256": cpu_plan.manifest.sha256})
        write_state({**base_state, "status": INCOMPLETE}, environ)
        report = install_variant(cpu_plan, reporter, True, environ)
    with reporter.step(MODELS_STEP):
        needed = sum(model_file.size for model_file in model_downloads.missing_model_files(
            locations.models_dir(environ), plan.models))
        model_downloads.ensure_model_files(plan.models, locations.models_dir(environ),
                                           lambda done, _total: reporter.update(MODELS_STEP, done, needed, "bytes"))
    shutil.rmtree(wheels_dir(environ), ignore_errors=True)
    state = {**base_state, "status": INSTALLED, "device": report.get("device", "")}
    write_state(state, environ)
    engine_environment.activate(environ)
    return state


def check_current_process(variant: str, modules: Sequence[str]) -> dict:
    """What check-engines reports: torch computes a small product on the variant's device and every module imports."""
    try:
        import torch

        from zapada.runtime import device

        backend = gpu_probe.Selection(variant).backend
        torch_device = device.torch_device_name(backend) if backend != gpu_probe.CPU else "cpu"
        if backend != gpu_probe.CPU and device.detect_backend(torch) != backend:
            return {"ok": False, "device": "cpu", "detail": f"torch does not see the {backend} device"}
        matrix = torch.ones((64, 64), device=torch_device)
        if float((matrix @ matrix).sum().item()) != 64.0 ** 3:
            return {"ok": False, "device": torch_device, "detail": "wrong result on the device"}
        for module in modules:
            importlib.import_module(module)
    except Exception as error:
        return {"ok": False, "device": "", "detail": str(ErrorInfo.from_exception(error))}
    return {"ok": True, "device": torch_device, "detail": ""}


def engine_modules() -> list[str]:
    from zapada.runtime.engines import ENGINES

    return sorted({module for engine in ENGINES.values() for module in engine.required_modules})


def run_check_engines(arguments: Sequence[str]) -> int:
    """check-engines [--variant V]: prints one report line and exits with 0 only if everything answered."""
    parser = argparse.ArgumentParser(prog="check-engines")
    parser.add_argument("--variant", choices=gpu_probe.VARIANTS, default=gpu_probe.CPU)
    options = parser.parse_args(arguments)
    report = check_current_process(options.variant, engine_modules())
    print(CHECK_PREFIX + json.dumps(report), flush=True)
    return 0 if report["ok"] else 1


def run_install_engines(arguments: Sequence[str]) -> int:
    """install-engines [--variant auto|cpu|...] [--plan]: installs the AI engine (or only prints the plan as JSON)."""
    parser = argparse.ArgumentParser(prog="install-engines")
    parser.add_argument("--variant", choices=("auto", *gpu_probe.VARIANTS), default="auto")
    parser.add_argument("--plan", action="store_true")
    options = parser.parse_args(arguments)

    def install() -> int:
        selection = None if options.variant == "auto" else gpu_probe.Selection(options.variant)
        plan = make_plan(selection)
        if options.plan:
            print(json.dumps(plan.to_payload()), flush=True)
            return 0
        state = install_engines(plan)
        print(f"AI engine installed: {state['variant']} ({state.get('device', '')})", flush=True)
        return 0

    return run_cli(install)
