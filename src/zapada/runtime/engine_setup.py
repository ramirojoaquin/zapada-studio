"""Installs the AI engine of an installed app: PyTorch for the machine's GPU and the engines' own packages, plus every
model, Whisper, the lyrics alignment models of the interface language and the MuseScore and Audiveris add-ons, so the
first song never waits for a download. It is what the first start window queues (`install-engines`).

1. Plan: `gpu_probe` picks the variant, its manifest (`<bundle>/share/engines/<system>-<variant>.json`, built by
   scripts/build-engine-manifests.py) lists the wheels (for ROCm only the GPU family's ones), and the plan adds up what
   is still to download, what it takes installed and the free space. Without room for both it does not start.
2. Download the wheels to `<engines>/wheels` with the models downloader (ranges over several connections, a `.part`
   that resumes, sha256 before keeping a file), several files at a time with the connections shared among them.
3. Install them with the embedded uv into `<engines>/site-packages.partial` (`--target`, no index, no network, no
   dependencies: the manifest is the full list) and only then swap it with `site-packages`.
4. Check it in a new process (`check-engines`: torch computes on the device and every engine's modules import).
   If the GPU does not answer, the CPU manifest is installed instead (only its torch wheels are new) and the state
   says why (announced with the `cpu-fallback` milestone: that download is not in the figure of the plan).
5. Download everything else that is pending (`first_start_downloads`: models, Whisper, alignment models, add-ons and the
   sound packs the person chose) as one step, then delete the wheels. The models and Whisper are required; an
   alignment model, an add-on or a sound pack that fails
   is recorded in the state (`failed_downloads`) and does not fail the install.

Every stretch that can take a while says what it does (`phase`, `subject`, `progress` in files, packages and modules;
see "The AI engine update" in docs/formats.md), so the window never sits still.

A new app version brings a new manifest, and the engine is updated wheel by wheel (`zapada.runtime.engine_delta`):
the plan diffs the manifest with the installed wheels (the state lists them), steps 2 and 3 download and install only
the new or changed ones over a hard-linked copy of `site-packages` and uninstall the ones it no longer lists, and the
copy is swapped in as above. A manifest whose wheels are all installed (only its metadata changed) downloads nothing:
`needs_setup` records it in the state. Another variant or Python is installed in full.

An app that already has the engine installed (same manifest) only runs step 5 (`top_up`): the window offers what is
missing of the set and nothing of the engine is reinstalled.

`<engines>/state.json` records the result; an interrupted install leaves `incomplete` and the next start runs it
again (every step is idempotent). Progress goes out with the zapada.progress protocol, and the download steps also say
which files are in flight (`subject` of kind `downloads`). Only one process installs at a time (`install_lock`): a
second `install-engines` waits for the first and, if that one finished the job, leaves. Format in docs/formats.md.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from filelock import FileLock, Timeout

from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.files import write_json_atomically
from zapada.progress import (
    PHASE_COMPILING_PACKAGES,
    PHASE_LOADING_TORCH,
    PHASE_REMOVING_PACKAGES,
    PHASE_SWAPPING_ENGINE,
    PHASE_TESTING_DEVICE,
    PREFIX,
    PlannedStep,
    ProgressReporter,
    parse_line,
)
from zapada.runtime import (
    bundle,
    engine_delta,
    engine_environment,
    first_start_downloads,
    gpu_probe,
    locations,
    model_downloads,
    sound_downloads,
)
from zapada.runtime.engine_delta import InstalledWheel, WheelDelta
from zapada.runtime.first_start_downloads import PendingDownload
from zapada.runtime.model_downloads import ModelFile
from zapada.runtime.processes import console_interpreter, hidden_window_options, kill_process_tree

STATE_FILE = "state.json"
WHEELS_FOLDER = "wheels"
MANIFEST_VARIABLE = "ZAPADA_ENGINE_MANIFESTS"
STATE_VERSION = 1
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"
INSTALLED = "installed"
INCOMPLETE = "incomplete"
# Measured on Linux with NVIDIA: 3.77 GB of wheels take 7.0 GB installed.
INSTALLED_PER_DOWNLOADED = 1.9
FREE_SPACE_MARGIN_BYTES = 512 << 20
LOCK_NAME = ".install.lock"
DOWNLOADS_SUBJECT = "downloads"
PACKAGES_SUBJECT = "packages"
MODULES_SUBJECT = "modules"
MAX_NAMED_PACKAGES = 3
CHECK_TIMEOUT_SECONDS = 600
CHECK_PREFIX = "@@zapada-engine-check "

DOWNLOAD_STEP = "download-engine"
PREPARE_STEP = "prepare-engine"
INSTALL_STEP = "install-engine"
CHECK_STEP = "check-engine"
MODELS_STEP = "download-models"
# The install and the check take about this much, as the bytes the wheels weigh (what the progress bar weighs them by).
INSTALL_WEIGHT_PER_WHEEL_BYTE = 0.4
CHECK_WEIGHT_PER_WHEEL_BYTE = 0.05
# Linking the 53,500 files of the Linux CPU engine (0.53 GB of wheels) took 1.8 s, its full install 9.7 s.
LINK_WEIGHT_PER_WHEEL_BYTE = 0.08
# How often the install looks at how many packages uv has put in place, in seconds.
INSTALL_POLL_SECONDS = 0.5
# `ready` milestone of the job: the graphics card did not answer the check and the processor engine is being installed.
CPU_FALLBACK_MILESTONE = "cpu-fallback"
CHECK_EVENTS = ("progress", "phase", "subject")
INSTALL_MODE = "install"
TOP_UP_MODE = "top-up"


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
        return [wheel for wheel in self.wheels if not wheel.gfx or covers_family(wheel.gfx, gfx)]

    @property
    def gfx_families(self) -> set[str]:
        """The GPU families with wheels of their own (not the groups)."""
        return {wheel.gfx for wheel in self.wheels if wheel.gfx and not is_family_group(wheel.gfx)}


def is_family_group(wheel_gfx: str) -> bool:
    """Whether a wheel's `gfx` names a group of families: AMD ships the code several families share as `gfx110x`
    (gfx1100 to gfx110f) or `gfx12-0` (gfx1200 to gfx120f)."""
    return wheel_gfx.endswith("x") or "-" in wheel_gfx


def covers_family(wheel_gfx: str, gfx: str) -> bool:
    """Whether a wheel of one GPU family or of a group of them (`is_family_group`) belongs to the family `gfx`."""
    if not is_family_group(wheel_gfx):
        return wheel_gfx == gfx
    major, _, minor = wheel_gfx.removesuffix("x").partition("-")
    return bool(gfx) and gfx.startswith(major + minor)


@dataclass(frozen=True)
class Plan:
    """What the install of `selection` takes: the wheels (all of them, and in `delta` the ones to install and to
    uninstall) and the rest of the set still to download, the space they need and the space there is.
    `download_bytes` counts everything pending."""

    selection: gpu_probe.Selection
    manifest: Manifest
    wheels: list[EngineWheel]
    delta: WheelDelta[EngineWheel]
    download_bytes: int
    installed_bytes: int
    free_bytes: int
    pending_wheels: list[ModelFile] = field(default_factory=list)
    downloads: list[PendingDownload] = field(default_factory=list)

    @property
    def needed_bytes(self) -> int:
        return self.download_bytes + self.installed_bytes + FREE_SPACE_MARGIN_BYTES

    @property
    def has_space(self) -> bool:
        return self.free_bytes >= self.needed_bytes

    @property
    def disk_bytes(self) -> int:
        """What stays on disk at the end: the installed engine plus the models and add-ons (the wheels are deleted)."""
        return self.installed_bytes + sum(item.size for item in self.downloads)

    @property
    def is_update(self) -> bool:
        """Whether it updates an installed engine (only the wheels that changed) instead of installing all of it."""
        return not self.delta.is_full

    def to_payload(self) -> dict:
        return {**self.selection.to_payload(), "mode": INSTALL_MODE, "is_update": self.is_update,
                "download_bytes": self.download_bytes, "installed_bytes": self.installed_bytes,
                "disk_bytes": self.disk_bytes, "free_bytes": self.free_bytes, "has_space": self.has_space}


@dataclass(frozen=True)
class TopUpPlan:
    """What an app with the engine already installed still downloads (the models, Whisper, alignment models and
    add-ons that are missing) and the space for it."""

    downloads: list[PendingDownload]
    download_bytes: int
    installed_bytes: int
    free_bytes: int

    @property
    def needed_bytes(self) -> int:
        return self.download_bytes + self.installed_bytes + FREE_SPACE_MARGIN_BYTES

    @property
    def has_space(self) -> bool:
        return self.free_bytes >= self.needed_bytes

    @property
    def disk_bytes(self) -> int:
        """What stays on disk at the end: the installed engine plus the models and add-ons (the wheels are deleted)."""
        return self.installed_bytes + sum(item.size for item in self.downloads)

    def to_payload(self) -> dict:
        return {"mode": TOP_UP_MODE, "download_bytes": self.download_bytes, "installed_bytes": self.installed_bytes,
                "disk_bytes": self.disk_bytes, "free_bytes": self.free_bytes, "has_space": self.has_space}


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


def live_site_packages(environ: Mapping[str, str] | None = None) -> Path | None:
    """The installed engine's packages, after undoing a swap that an interruption left half done."""
    engine_delta.restore_interrupted_swap(engine_environment.engine_site_packages(environ))
    return engine_environment.installed_site_packages(environ)


def installed_wheels(variant: str, environ: Mapping[str, str] | None = None) -> dict[str, InstalledWheel | None] | None:
    """What the installed engine has, for a plan of `variant` (`engine_delta.installed_wheels`)."""
    return engine_delta.installed_wheels(read_state(environ), live_site_packages(environ), variant, PYTHON_VERSION)


def needs_setup(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the first start window has to install the engine: only in an installed app with manifests, and only
    while there is no complete install of the manifest it brings (a new app version may bring a new one). A new
    manifest whose wheels are all installed already (only its metadata changed) needs nothing: it is recorded in the
    state right here, so the next start does not compare again."""
    folder = manifests_dir(environ)
    if folder is None or not folder.is_dir():
        return False
    state = read_state(environ)
    if state is None or state.get("status") != INSTALLED or live_site_packages(environ) is None:
        return True
    try:
        current = manifest_for(state["variant"], folder)
    except (KeyError, CodedError):
        return True
    if current.sha256 == state.get("manifest_sha256"):
        return False
    wheels = current.wheels_for(state.get("gfx", ""))
    if not engine_delta.diff_wheels(installed_wheels(current.variant, environ), wheels).is_empty:
        return True
    write_state({**without_version(state), "manifest_sha256": current.sha256,
                 "wheels": engine_delta.wheel_entries(wheels)}, environ)
    return False


def needs_engine_scan(environ: Mapping[str, str] | None = None) -> bool:
    """Whether `needs_setup` will have to read the installed engine's `.dist-info` folders (a state written by 0.3.3 or
    before, which has no `wheels`, meets a new manifest): that reads every `RECORD` of a multi-GB engine, so the app
    asks it outside the interface thread. Only reads the state and hashes the manifest."""
    folder = manifests_dir(environ)
    state = read_state(environ)
    if folder is None or state is None or state.get("status") != INSTALLED or "wheels" in state:
        return False
    try:
        return manifest_for(state["variant"], folder).sha256 != state.get("manifest_sha256")
    except (KeyError, CodedError):
        return False


def without_version(state: Mapping) -> dict:
    return {key: value for key, value in state.items() if key != "version"}


def wheels_dir(environ: Mapping[str, str] | None = None) -> Path:
    return locations.engines_dir(environ) / WHEELS_FOLDER


def free_space(environ: Mapping[str, str] | None = None) -> int:
    """Free bytes where the engine is installed (the nearest folder that exists)."""
    engines_folder = locations.engines_dir(environ)
    existing = next(folder for folder in (engines_folder, *engines_folder.parents) if folder.exists())
    return shutil.disk_usage(existing).free


def unpacked_bytes(downloads: Sequence[PendingDownload]) -> int:
    """Disk the add-ons take unpacked, besides their download (a package unpacks to about its own size)."""
    return sum(item.size for item in downloads if item.kind == first_start_downloads.ADDON)


def make_top_up_plan(languages: Sequence[str] = (), environ: Mapping[str, str] | None = None,
                     platform: str | None = None, sounds: Sequence[str] = ()) -> TopUpPlan:
    downloads = first_start_downloads.pending_downloads(languages, environ, platform, sounds)
    return TopUpPlan(downloads, sum(item.size for item in downloads), unpacked_bytes(downloads), free_space(environ))


def setup_mode(languages: Sequence[str] = (), environ: Mapping[str, str] | None = None) -> str | None:
    """What the first start window has to do: INSTALL_MODE (no complete engine), TOP_UP_MODE (the engine is there but
    something of the set is missing: a new interface language, an interrupted run) or
    None. Like `needs_setup`, only an installed app has either."""
    if needs_setup(environ):
        return INSTALL_MODE
    folder = manifests_dir(environ)
    if folder is None or not folder.is_dir():
        return None
    return TOP_UP_MODE if first_start_downloads.pending_downloads(languages, environ) else None


def make_plan(selection: gpu_probe.Selection | None = None, environ: Mapping[str, str] | None = None,
              platform: str | None = None, probe: Callable[..., gpu_probe.Selection] = gpu_probe.select_engine,
              languages: Sequence[str] = (), installed: Mapping[str, InstalledWheel | None] | None = None,
              sounds: Sequence[str] = ()) -> Plan:
    """The plan for this machine (or for `selection`): reads the ROCm manifest first, because the probe needs to know
    which AMD families have a wheel. `languages` are the interface languages whose alignment model is downloaded and
    `sounds` the ids of the sound packs chosen, which download after everything else.
    It diffs the manifest with `installed`, or with what the installed engine has when that is not given."""
    folder = manifests_dir(environ)
    if folder is None:
        raise CodedError("engine-manifest-unreadable", "this app brings no AI engine manifests", path="")
    if selection is None:
        rocm = folder / f"{platform_key(platform)}-{gpu_probe.ROCM}.json"
        families = load_manifest(rocm).gfx_families if rocm.is_file() else set()
        selection = probe(system=platform, rocm_families=families)
    manifest = manifest_for(selection.variant, folder, platform)
    wheels = manifest.wheels_for(selection.gfx)
    if installed is None:
        installed = installed_wheels(selection.variant, environ)
    delta = engine_delta.diff_wheels(installed, wheels)
    pending_wheels = model_downloads.missing_model_files(wheels_dir(environ),
                                                         [wheel.model_file() for wheel in delta.install])
    downloads = first_start_downloads.pending_downloads(languages, environ, platform, sounds)
    return Plan(selection, manifest, wheels, delta, sum(wheel.size for wheel in pending_wheels) + sum(
        item.size for item in downloads), int(sum(wheel.size for wheel in delta.install) * INSTALLED_PER_DOWNLOADED)
        + unpacked_bytes(downloads), free_space(environ), pending_wheels, downloads)


def download_files(files: Sequence[ModelFile], directory: Path, on_bytes: Callable[[int], None],
                   on_active: Callable[[list[str]], None] | None = None) -> None:
    """Downloads files several at a time, sharing the process's connections (`model_downloads.download_model_files`);
    `on_bytes` gets the total downloaded so far and `on_active` the names of the files in flight."""
    model_downloads.download_model_files(files, directory, lambda done, _total: on_bytes(done), on_active)


@contextmanager
def install_lock(environ: Mapping[str, str] | None = None) -> Iterator[bool]:
    """Only one process installs the engine at a time (two would write the same `site-packages.partial` and wheels).
    Yields whether it had to wait for another one: that one may have left everything done."""
    engines_folder = locations.engines_dir(environ)
    engines_folder.mkdir(parents=True, exist_ok=True)
    lock = FileLock(engines_folder / LOCK_NAME)
    has_waited = False
    try:
        lock.acquire(timeout=0)
    except Timeout:
        has_waited = True
        print("Another process is installing the AI engine: waiting for it to finish", flush=True)
        lock.acquire()
    try:
        yield has_waited
    finally:
        lock.release()


def find_uv() -> Path:
    """The uv the installer brings (bin is on PATH in an installed app) or the developer's one."""
    found = shutil.which("uv")
    if found is None:
        raise CodedError("engine-install-failed", "uv is missing", tool="uv")
    return Path(found)


def install_wheels(wheel_files: Sequence[Path], target: Path, environ: Mapping[str, str] | None = None,
                   on_installed: Callable[[int, bool], None] | None = None) -> None:
    """Installs the wheels into a new `target` folder with uv: no index, no network, no cache (the wheels are already
    verified and a cache would double the disk used), no dependency resolution (the manifest is the full list), and no
    uv configuration (a `pyproject.toml` or `uv.toml` of the folder it runs in would add its own requirements).
    uv reports nothing while it works, so `on_installed(count, is_running)` is told every INSTALL_POLL_SECONDS how many
    packages already have their `.dist-info` in `target`, and once more when uv ended."""
    shutil.rmtree(target, ignore_errors=True)
    command = [str(find_uv()), "pip", "install", "--no-config", "--python", console_interpreter(), "--target",
               str(target), "--no-deps", "--offline", "--no-index", "--no-cache", "--compile-bytecode", "--link-mode",
               "copy", "--quiet", *map(str, wheel_files)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          env=dict(os.environ if environ is None else environ), **hidden_window_options()) as process:
        while True:
            if on_installed is not None:
                on_installed(engine_delta.count_dist_infos(target), True)
            try:
                output, errors = process.communicate(timeout=INSTALL_POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                continue
    if on_installed is not None and process.returncode == 0:
        on_installed(engine_delta.count_dist_infos(target), False)
    if process.returncode != 0:
        raise CodedError("engine-install-failed", (errors or output).strip()[-2000:], tool="uv")


def check_engine(site_packages: Path, variant: str, environ: Mapping[str, str] | None = None,
                 on_event: Callable[[dict], None] | None = None) -> dict:
    """Runs check-engines in a new process with the new packages and returns its report ({"ok", "device",
    "detail"}). A process that does not report counts as a failure with its last output. The progress, phase and
    subject events the process sends as it works go to `on_event` as they arrive."""
    environment = dict(os.environ if environ is None else environ)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(filter(None, (existing, str(site_packages))))
    command = [console_interpreter(), "-m", "zapada", "check-engines", "--variant", variant]
    output: list[str] = []
    report: dict | None = None
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=environment,
                          **hidden_window_options()) as process:
        has_timed_out = threading.Event()

        def stop_for_timeout() -> None:
            # The whole tree: a process the check started keeps the output pipe open, and the read below would wait
            # for it to end on its own.
            has_timed_out.set()
            kill_process_tree(process.pid)

        timer = threading.Timer(CHECK_TIMEOUT_SECONDS, stop_for_timeout)
        timer.start()
        try:
            for line in process.stdout:
                line = line.rstrip("\n")
                if line.startswith(CHECK_PREFIX):
                    report = json.loads(line.removeprefix(CHECK_PREFIX))
                    continue
                event = parse_line(line) if line.startswith(PREFIX) else None
                if event is None:
                    output.append(line)
                elif on_event is not None and event["event"] in CHECK_EVENTS:
                    on_event(event)
        finally:
            timer.cancel()
    if has_timed_out.is_set():
        return {"ok": False, "device": "", "detail": f"check-engines took more than {CHECK_TIMEOUT_SECONDS} s"}
    if report is not None:
        return report
    return {"ok": False, "device": "", "detail": "\n".join(output).strip()[-2000:]}


def prepare_copy(live: Path, partial: Path, delta: WheelDelta, reporter: ProgressReporter) -> None:
    """The PREPARE_STEP of an update: builds in `partial` the live engine with the uninstalls of `delta` applied,
    without writing into the live one (see `zapada.runtime.engine_delta`): hard links to its files, then the
    uninstall by `RECORD`. It tells how many files it linked of the total, and what it removes."""
    shutil.rmtree(partial, ignore_errors=True)
    engine_delta.link_tree(live, partial, lambda done, total: reporter.update(PREPARE_STEP, done, total, "files"))
    if delta.remove:
        reporter.phase(PREPARE_STEP, PHASE_REMOVING_PACKAGES, count=len(delta.remove),
                       names=", ".join(sorted(delta.remove)[:MAX_NAMED_PACKAGES]))
        engine_delta.uninstall(partial, delta.remove)


def install_new_wheels(wheel_files: Sequence[Path], names: Sequence[str], target: Path, reporter: ProgressReporter,
                       environ: Mapping[str, str] | None = None) -> None:
    """Installs `wheel_files` into the new folder `target` inside the INSTALL_STEP: names the packages and tells how
    many are in place of the total; once they all are and uv still works, it is compiling their bytecode."""
    reporter.subject(INSTALL_STEP, PACKAGES_SUBJECT, list(names))
    is_compiling = False

    def report_installed(count: int, is_running: bool) -> None:
        nonlocal is_compiling
        reporter.update(INSTALL_STEP, count, len(wheel_files), "packages")
        if is_running and count >= len(wheel_files) and not is_compiling:
            is_compiling = True
            reporter.phase(INSTALL_STEP, PHASE_COMPILING_PACKAGES)

    install_wheels(wheel_files, target, environ, report_installed)


def install_variant(plan: Plan, reporter: ProgressReporter, must_pass: bool, state: Mapping,
                    environ: Mapping[str, str] | None = None) -> dict:
    """Downloads and installs the wheels of the plan's delta (all of them on a full install) and checks the engine;
    returns the check report. Once the new packages are in place `state` is written with them (still incomplete).
    With `must_pass` a failed check fails the step instead (there is nothing left to fall back to)."""
    engines_folder = locations.engines_dir(environ)
    files = [wheel.model_file() for wheel in plan.delta.install]
    with reporter.step(DOWNLOAD_STEP):
        pending = model_downloads.missing_model_files(wheels_dir(environ), files)
        total = sum(model_file.size for model_file in pending)
        download_files(pending, wheels_dir(environ), lambda done: reporter.update(DOWNLOAD_STEP, done, total, "bytes"),
                       lambda names: reporter.subject(DOWNLOAD_STEP, DOWNLOADS_SUBJECT, names))
    target = engine_environment.engine_site_packages(environ)
    partial = engines_folder / f"{engine_environment.SITE_PACKAGES}.partial"
    if is_copied(plan):
        with reporter.step(PREPARE_STEP), engine_write_errors():
            prepare_copy(target, partial, plan.delta, reporter)
    with reporter.step(INSTALL_STEP):
        if not plan.delta.is_empty:
            wheel_files = [wheels_dir(environ) / model_file.name for model_file in files]
            names = [engine_delta.canonical_name(wheel.name) for wheel in plan.delta.install]
            with engine_write_errors():
                if plan.delta.is_full:
                    install_new_wheels(wheel_files, names, partial, reporter, environ)
                else:
                    staging = partial.with_name(f"{engine_environment.SITE_PACKAGES}.staging")
                    install_new_wheels(wheel_files, names, staging, reporter, environ)
                    engine_delta.move_tree(staging, partial)
                reporter.phase(INSTALL_STEP, PHASE_SWAPPING_ENGINE)
                engine_delta.swap_in(partial, target)
        write_state({**state, "status": INCOMPLETE, "wheels": engine_delta.wheel_entries(plan.wheels)}, environ)
    with reporter.step(CHECK_STEP):
        report = check_engine(target, plan.selection.variant, environ, reporter.forward)
        if must_pass and not report.get("ok"):
            raise CodedError("engine-check-failed", str(report.get("detail", ""))[-2000:])
    return report


@contextmanager
def engine_write_errors() -> Iterator[None]:
    """A file system error while building the new `site-packages` fails the step with its own code."""
    try:
        yield
    except OSError as error:
        raise CodedError("engine-install-failed", str(error), tool="site-packages") from error


def is_copied(plan: Plan) -> bool:
    """Whether the new `site-packages` starts as a hard-linked copy of the live one (an update with something to
    change) instead of an empty folder: the PREPARE_STEP exists only then."""
    return plan.is_update and not plan.delta.is_empty


def planned_steps(plan: Plan) -> list[PlannedStep]:
    """The steps weighed by the bytes each takes, so the one bar moves at the pace of the whole first start."""
    wheel_bytes = sum(wheel.size for wheel in plan.wheels)
    install_bytes = sum(wheel.size for wheel in plan.delta.install) * INSTALL_WEIGHT_PER_WHEEL_BYTE
    pending_wheel_bytes = sum(model_file.size for model_file in plan.pending_wheels)
    downloads_bytes = sum(item.size for item in plan.downloads)
    prepare = [(PREPARE_STEP, wheel_bytes * LINK_WEIGHT_PER_WHEEL_BYTE)] if is_copied(plan) else []
    weights = ((DOWNLOAD_STEP, pending_wheel_bytes), *prepare, (INSTALL_STEP, install_bytes),
               (CHECK_STEP, wheel_bytes * CHECK_WEIGHT_PER_WHEEL_BYTE), (MODELS_STEP, downloads_bytes))
    return [PlannedStep(step, weight) for step, weight in weights]


def subject_file_names(labels: Sequence[str]) -> list[str]:
    """The file names of the `downloads` subject of a step: the labels are `kind:name` (a model, a sound pack...), in
    the order their downloads started, so the first one is the largest file in flight (`model_downloads`)."""
    return [label.split(":", 1)[-1] for label in labels]


def download_set(downloads: Sequence[PendingDownload], reporter: ProgressReporter) -> list[dict]:
    """The MODELS_STEP: downloads everything pending of the set, the largest first so the interface names the largest
    file in flight; returns the optional items that failed, as the state records them. A required item that fails fails
    the step."""
    total = sum(item.size for item in downloads)
    with reporter.step(MODELS_STEP):
        failed = first_start_downloads.download_all(
            sorted(downloads, key=lambda item: item.size, reverse=True),
            lambda done, _total: reporter.update(MODELS_STEP, done, total, "bytes"),
            lambda names: reporter.subject(MODELS_STEP, DOWNLOADS_SUBJECT, names))
    return [item.to_payload() for item in failed]


def install_engines(plan: Plan, reporter: ProgressReporter | None = None,
                    environ: Mapping[str, str] | None = None) -> dict:
    """Runs the plan (see the module docstring) and returns the state it wrote. Its `wheels` are always those of the
    live `site-packages`: written right after each swap, and left out while they are not known."""
    reporter = reporter or ProgressReporter()
    reporter.plan(planned_steps(plan))
    if not plan.has_space:
        error = CodedError("engine-no-space", path=str(locations.engines_dir(environ)),
                           needed_mb=plan.needed_bytes >> 20, free_mb=plan.free_bytes >> 20)
        reporter.fail(DOWNLOAD_STEP, error.info)
        raise error
    selection = plan.selection
    base_state = {"variant": selection.variant, "backend": selection.backend, "gpu_name": selection.gpu_name,
                  "driver": selection.driver, "gfx": selection.gfx, "fallback_reason": selection.fallback_reason,
                  "fallback_detail": "", "manifest_sha256": plan.manifest.sha256, "python": PYTHON_VERSION}
    previous = read_state(environ) or {}
    live_wheels = {"wheels": previous["wheels"]} if plan.is_update and "wheels" in previous else {}
    write_state({**base_state, "status": INCOMPLETE, **live_wheels}, environ)
    is_cpu = selection.variant == gpu_probe.CPU
    report = install_variant(plan, reporter, is_cpu, base_state, environ)
    installed_plan = plan
    if not report.get("ok"):
        # The CPU engine is a delta of the one just installed: only the torch wheels change.
        just_installed = {engine_delta.canonical_name(wheel.name): InstalledWheel(wheel.filename, wheel.sha256)
                          for wheel in plan.wheels}
        installed_plan = make_plan(gpu_probe.Selection(gpu_probe.CPU, selection.gpu_name, selection.driver), environ,
                                   installed=just_installed)
        base_state.update({"variant": gpu_probe.CPU, "backend": gpu_probe.CPU, "fallback_reason": "check-failed",
                           "fallback_detail": str(report.get("detail", ""))[-500:],
                           "manifest_sha256": installed_plan.manifest.sha256})
        write_state({**base_state, "status": INCOMPLETE, "wheels": engine_delta.wheel_entries(plan.wheels)}, environ)
        reporter.ready(CPU_FALLBACK_MILESTONE)
        report = install_variant(installed_plan, reporter, True, base_state, environ)
    failed = download_set(plan.downloads, reporter)
    shutil.rmtree(wheels_dir(environ), ignore_errors=True)
    state = {**base_state, "status": INSTALLED, "device": report.get("device", ""), "failed_downloads": failed,
             "wheels": engine_delta.wheel_entries(installed_plan.wheels)}
    write_state(state, environ)
    engine_environment.activate(environ)
    return state


def top_up(plan: TopUpPlan, reporter: ProgressReporter | None = None,
           environ: Mapping[str, str] | None = None) -> dict:
    """Downloads what an installed engine's set is missing, without touching the engine, and returns the state with
    the optional items that failed this time (the ones that now arrived are no longer listed)."""
    reporter = reporter or ProgressReporter()
    state = read_state(environ)
    if state is None or state.get("status") != INSTALLED:
        raise CodedError("engine-install-failed", "the AI engine is not installed, so there is nothing to complete",
                         tool="top-up")
    reporter.plan([PlannedStep(MODELS_STEP, 1.0)])
    if not plan.has_space:
        error = CodedError("engine-no-space", path=str(locations.engines_dir(environ)),
                           needed_mb=plan.needed_bytes >> 20, free_mb=plan.free_bytes >> 20)
        reporter.fail(MODELS_STEP, error.info)
        raise error
    failed = download_set(plan.downloads, reporter)
    state = {**without_version(state), "failed_downloads": failed}
    write_state(state, environ)
    return state


def check_current_process(variant: str, modules: Sequence[str], reporter: ProgressReporter | None = None) -> dict:
    """What check-engines reports: torch computes a small product on the variant's device and every module imports.
    `reporter` tells, as the check goes, what it is loading and how many modules are in (CHECK_STEP, already started
    by the caller); without one nothing is reported."""
    if reporter is None:
        reporter = ProgressReporter(stream=io.StringIO())
        reporter.start(CHECK_STEP)
    try:
        reporter.phase(CHECK_STEP, PHASE_LOADING_TORCH)
        import torch

        from zapada.runtime import device

        backend = gpu_probe.Selection(variant).backend
        torch_device = device.torch_device_name(backend) if backend != gpu_probe.CPU else "cpu"
        reporter.phase(CHECK_STEP, PHASE_TESTING_DEVICE,
                       device=gpu_probe.CPU if backend == gpu_probe.CPU else "gpu")
        if backend != gpu_probe.CPU and device.detect_backend(torch) != backend:
            return {"ok": False, "device": "cpu", "detail": f"torch does not see the {backend} device"}
        matrix = torch.ones((64, 64), device=torch_device)
        if float((matrix @ matrix).sum().item()) != 64.0 ** 3:
            return {"ok": False, "device": torch_device, "detail": "wrong result on the device"}
        for done, module in enumerate(modules):
            reporter.subject(CHECK_STEP, MODULES_SUBJECT, [module])
            reporter.update(CHECK_STEP, done, len(modules), "modules")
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
    reporter = ProgressReporter()
    reporter.start(CHECK_STEP)
    report = check_current_process(options.variant, engine_modules(), reporter)
    print(CHECK_PREFIX + json.dumps(report), flush=True)
    return 0 if report["ok"] else 1


def run_install_engines(arguments: Sequence[str]) -> int:
    """install-engines [--variant auto|cpu|...] [--languages es,en] [--sounds pack,...] [--top-up]
    [--plan]: installs the AI engine and
    everything the first song needs (or only prints the plan as JSON). `--languages` are the interface languages
    whose alignment model is downloaded besides English's; `--sounds` are the sound packs to download after the engine
    (`sound_downloads`); `--top-up` downloads only what an installed engine's set is missing."""
    parser = argparse.ArgumentParser(prog="install-engines")
    parser.add_argument("--variant", choices=("auto", *gpu_probe.VARIANTS), default="auto")
    parser.add_argument("--languages", default="")
    parser.add_argument("--sounds", default="")
    parser.add_argument("--top-up", action="store_true")
    parser.add_argument("--plan", action="store_true")
    options = parser.parse_args(arguments)
    languages = [language for language in options.languages.split(",") if language]
    sounds = [pack_id for pack_id in options.sounds.split(",") if pack_id]
    unknown = [pack_id for pack_id in sounds if pack_id not in sound_downloads.load_packs()]
    if unknown:
        parser.error(f"unknown sound pack {unknown[0]!r}")

    def install() -> int:
        if options.plan:
            return print_plan()
        with install_lock() as has_waited:
            if options.top_up:
                top_up_plan = make_top_up_plan(languages, sounds=sounds)
                state = top_up(top_up_plan)
                print(f"AI engine complete: {len(state['failed_downloads'])} download(s) failed", flush=True)
                return 0
            if has_waited and not needs_setup():
                print("AI engine already installed by the other process", flush=True)
                return 0
            selection = None if options.variant == "auto" else gpu_probe.Selection(options.variant)
            state = install_engines(make_plan(selection, languages=languages, sounds=sounds))
            print(f"AI engine installed: {state['variant']} ({state.get('device', '')})", flush=True)
            return 0

    def print_plan() -> int:
        if options.top_up:
            payload = make_top_up_plan(languages, sounds=sounds).to_payload()
        else:
            selection = None if options.variant == "auto" else gpu_probe.Selection(options.variant)
            payload = make_plan(selection, languages=languages, sounds=sounds).to_payload()
        print(json.dumps(payload), flush=True)
        return 0

    return run_cli(install)
