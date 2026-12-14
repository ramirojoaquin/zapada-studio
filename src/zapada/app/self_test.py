"""`self-test`: the smoke check of an installed app, without a window (QT_QPA_PLATFORM=offscreen). It opens Qt, loads
libmpv, Signalsmith Stretch, sfizz and PortAudio, runs ffmpeg, ffprobe, uv, Deno, fluidsynth (a short MIDI to WAV
with the bundled soundfont) and sfizz_render, checks that yt-dlp detects the bundled Deno (offline: its verbose
header), imports the modules of every step the app runs as a subprocess, compiles the engine scripts, reads the engine
manifests and unpacks a synthetic .deb. In an installed app it fails if any program or library was found outside the
installation (a system libmpv, say). One line per check; the exit code is the number of failed checks.

    python -m zapada.app.self_test [--show-first-start] [--unpack-sample <installer>]

`--show-first-start` also opens the main window and the first start window with its plan (the plan only looks at the
graphics card and the disk; the download is not started) and prints the window's text. `--unpack-sample` unpacks the
given installer (.msi, .dmg or .AppImage) with the same function the add-on installer uses for that kind of package,
without downloading anything, and checks what came out.
"""
from __future__ import annotations

import io
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import mido

from zapada.audio import sfizz_library, soundfont, stretch
from zapada.runtime import addons, bundle
from zapada.runtime.processes import console_interpreter, hidden_window_options
from zapada.works import media_download
from zapada.works.media_listing import YT_DLP_COMMAND

TIMEOUT_SECONDS = 60


def inside_bundle(path: str | Path | None) -> str:
    """The path, or an error if the app is installed and the path is outside the installation."""
    if path is None:
        raise FileNotFoundError("not found")
    root = bundle.bundle_dir()
    if root is not None and not Path(path).resolve().is_relative_to(root.resolve()):
        raise RuntimeError(f"{path} is outside the installation {root}")
    return str(path)


def loaded_library_path(name: str) -> str:
    """Where the dynamic loader took a library from (Linux), to catch a system copy loaded by name."""
    maps = Path("/proc/self/maps")
    if not maps.is_file():
        return ""
    return next((line.split()[-1] for line in maps.read_text().splitlines() if f"/{name}" in line), "")


def check_qt() -> str:
    from PySide6.QtWidgets import QApplication

    application = QApplication.instance() or QApplication([sys.argv[0]])
    return f"Qt {application.platformName()}"


def check_mpv() -> str:
    import mpv

    from zapada.app.player.mpv_video import build_mpv_options

    player = mpv.MPV(**build_mpv_options(headless=True))
    version = player.mpv_version
    player.terminate()
    loaded = loaded_library_path("libmpv")
    if loaded:
        inside_bundle(loaded)
    return f"{version} {loaded}".strip()


def check_stretch() -> str:
    version = stretch.library_version()
    loaded = loaded_library_path("libzapada-stretch")
    if loaded:
        inside_bundle(loaded)
    return f"{version} {loaded}".strip()


def check_sfizz() -> str:
    path = inside_bundle(sfizz_library.find_libsfizz())
    sfizz_library.load_library(Path(path))
    return path


def check_portaudio() -> str:
    import sounddevice

    loaded = loaded_library_path("libportaudio")
    if loaded:
        inside_bundle(loaded)
    return f"{sounddevice.get_portaudio_version()[1]} {loaded}".strip()


def run_checked(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Runs a program and, if it fails, raises with its exit code and the end of its error output (a missing
    library, say), which a bare exit code would hide."""
    result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_SECONDS,
                            check=False, **hidden_window_options())
    if result.returncode != 0:
        output = (result.stderr or result.stdout).strip().splitlines()
        raise RuntimeError(f"{Path(command[0]).name} exited with {result.returncode}: {output[-1] if output else ''}")
    return result


def run_program(name: str, *arguments: str) -> str:
    program = inside_bundle(shutil.which(name))
    result = run_checked([program, *arguments])
    return (result.stdout or result.stderr).splitlines()[0] if (result.stdout or result.stderr) else program


def check_fluidsynth_render() -> str:
    soundfont_file = soundfont.find_soundfont_file()
    if soundfont_file is None:
        raise FileNotFoundError("no General MIDI soundfont")
    if bundle.is_bundled():
        inside_bundle(soundfont_file)
    with tempfile.TemporaryDirectory(prefix="zapada-self-test-") as folder:
        midi_path, wav_path = Path(folder) / "scale.mid", Path(folder) / "scale.wav"
        song = mido.MidiFile()
        track = mido.MidiTrack()
        song.tracks.append(track)
        for note in (60, 64, 67):
            track.append(mido.Message("note_on", note=note, velocity=90, time=0))
            track.append(mido.Message("note_off", note=note, velocity=0, time=240))
        song.save(midi_path)
        fluidsynth = inside_bundle(shutil.which("fluidsynth"))
        command = soundfont.build_fluidsynth_command(fluidsynth, soundfont_file, midi_path, wav_path)
        run_checked(command)
        size = wav_path.stat().st_size
    if size < 1000:
        raise RuntimeError(f"fluidsynth wrote {size} bytes")
    return f"{soundfont_file.name}, {size} bytes of WAV"


def check_deno() -> str:
    """The bundled Deno runs; from a checkout there is none to check."""
    if not bundle.is_bundled():
        return "from a checkout: the JavaScript runtime of the machine is used"
    deno = bundle.bundled_program("deno")
    if deno is None:
        raise FileNotFoundError("the installation has no bin/deno")
    return run_checked([str(deno), "--version"]).stdout.splitlines()[0]


JS_RUNTIMES_LINE = re.compile(r"JS runtimes: (?P<runtimes>.+)")


def check_yt_dlp_runtime() -> str:
    """yt-dlp, started as the app starts it and with the runtime the app passes it, reports that runtime in its verbose
    header (no URL, no network). In an installed app it has to be the bundled Deno, found and supported."""
    runtime = media_download.find_js_runtime()
    command = [*YT_DLP_COMMAND, "--js-runtimes", runtime, "--verbose"]
    result = subprocess.run(command, capture_output=True, text=True, errors="replace",
                            timeout=TIMEOUT_SECONDS, check=False, **hidden_window_options())
    found = JS_RUNTIMES_LINE.search(result.stderr + result.stdout)
    if found is None:
        raise RuntimeError(f"yt-dlp did not report its JavaScript runtimes: {result.stderr.strip()[-200:]}")
    reported = found.group("runtimes").strip()
    name = runtime.split(":", 1)[0]
    # yt-dlp lists every runtime it finds on the machine ("deno-2.9.8, node-24.23.0"), not only the one it was given.
    report = next((entry for entry in re.split(r",\s*", reported) if entry.startswith(f"{name}-")), "")
    if not report or "unsupported" in report:
        raise RuntimeError(f"yt-dlp was given {runtime} and reports {reported}")
    if bundle.is_bundled() and runtime != f"deno:{bundle.bundled_program('deno')}":
        raise RuntimeError(f"the app would pass yt-dlp {runtime}, not its bundled Deno")
    solver = subprocess.run(
        [console_interpreter(), "-c", "from yt_dlp.extractor.youtube.jsc._builtin.vendor import load_script\n"
         "assert load_script('yt.solver.core.js')"],
        capture_output=True, text=True, errors="replace", timeout=TIMEOUT_SECONDS, check=False,
        **hidden_window_options())
    if solver.returncode != 0:
        raise RuntimeError(f"yt-dlp cannot read the JavaScript of its challenge solver: {solver.stderr.strip()[-200:]}")
    return f"{report} ({runtime}), challenge solver readable"


def step_module_names() -> list[str]:
    """The modules the app runs as `python -m zapada <step>` (the commands that are a module)."""
    from functools import partial

    from zapada import cli

    return sorted({command.run.args[0] for command in cli.COMMANDS.values()
                   if isinstance(command.run, partial) and command.run.func is cli.run_module})


def check_step_modules() -> str:
    """Every step module imports in a child Python, as it does when the app queues the step."""
    names = step_module_names()
    program = "import importlib, sys\nfor name in sys.argv[1:]:\n    importlib.import_module(name)\n"
    run_checked([console_interpreter(), "-c", program, *names])
    return f"{len(names)} modules"


def check_engine_scripts() -> str:
    """The engine scripts are in the installation and compile (their packages arrive with the first start)."""
    folder = Path(__file__).resolve().parents[3] / "engines"
    scripts = [path for path in sorted(folder.rglob("*.py")) if "__pycache__" not in path.parts]
    if not scripts:
        raise FileNotFoundError(f"no engine script in {folder}")
    with tempfile.TemporaryDirectory(prefix="zapada-self-test-") as output:
        for index, script in enumerate(scripts):
            py_compile.compile(str(script), cfile=str(Path(output) / f"{index}.pyc"), doraise=True)
    return f"{len(scripts)} scripts"


def check_engine_manifests() -> str:
    """The installed app brings the engine manifests of its system, which the first start reads."""
    folder = bundle.engine_manifests_dir()
    if folder is None:
        return "from a checkout: built by scripts/build-engine-manifests.py"
    manifests = sorted(folder.glob(f"{bundle.platform_key()}-*.json"))
    if not manifests:
        raise FileNotFoundError(f"no {bundle.platform_key()} engine manifest in {folder}")
    for manifest in manifests:
        if not json.loads(manifest.read_text(encoding="utf-8")).get("wheels"):
            raise RuntimeError(f"{manifest.name} lists no wheels")
    return ", ".join(manifest.stem for manifest in manifests)


def check_unpack_deb() -> str:
    """The .deb unpacker (the Linux Audiveris add-on) on a synthetic package: ar container, zstd data tarball."""
    import zstandard

    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as tar:
        content = b"#!/bin/sh\n"
        member = tarfile.TarInfo("./opt/sample/bin/tool")
        member.size, member.mode = len(content), 0o755
        tar.addfile(member, io.BytesIO(content))
    data = zstandard.ZstdCompressor().compress(payload.getvalue())
    members = [("debian-binary", b"2.0\n"), ("data.tar.zst", data)]
    archive = b"!<arch>\n" + b"".join(
        f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(body):<10}`\n".encode("ascii") + body
        + (b"\n" if len(body) % 2 else b"") for name, body in members)
    with tempfile.TemporaryDirectory(prefix="zapada-self-test-") as folder:
        package, destination = Path(folder) / "sample.deb", Path(folder) / "out"
        package.write_bytes(archive)
        destination.mkdir()
        addons.unpack_deb(package, destination, "opt/sample")
        if (destination / "bin" / "tool").read_bytes() != b"#!/bin/sh\n":
            raise RuntimeError("the unpacked file is not the packed one")
    return "ar and zstd"


# Installer suffix -> (add-on unpacker, a path the unpacked installer must hold).
UNPACKERS: dict[str, tuple[Callable[[Path, Path], None], str]] = {
    ".msi": (addons.unpack_msi, "Zapada Studio.exe"),
    ".dmg": (addons.unpack_dmg, "Zapada Studio.app"),
    ".appimage": (addons.unpack_appimage, "squashfs-root/AppRun"),
}


def check_unpack_sample(installer: Path) -> str:
    """Unpacks this release's own installer with the add-on installer's unpacker for its kind (msiexec /a with the
    quoting msiexec needs, hdiutil attach and ditto, the AppImage's self-extraction)."""
    unpack, expected = UNPACKERS[installer.suffix.lower()]
    with tempfile.TemporaryDirectory(prefix="zapada-self-test-") as folder:
        destination = Path(folder) / "Unpacked with spaces"
        destination.mkdir()
        sample = Path(folder) / installer.name
        shutil.copy2(installer, sample)
        started = time.monotonic()
        unpack(sample, destination)
        if not (destination / expected).exists() and not any(destination.rglob(Path(expected).name)):
            raise FileNotFoundError(f"{expected} is not in the unpacked {installer.name}")
        return f"{installer.name} unpacked in {time.monotonic() - started:.0f} s"


def show_first_start() -> str:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog
    from zapada.app.main_window import MainWindow
    from zapada.app.settings import AppSettings
    from zapada.app.ui.workers import wait_for_background_work

    application = QApplication.instance() or QApplication([sys.argv[0]])
    folder = Path(tempfile.mkdtemp(prefix="zapada-self-test-settings-"))
    window = MainWindow(AppSettings(QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)))
    window.show()
    window.queue.enqueue = lambda *arguments, **keywords: None
    dialog = EngineSetupDialog(window.queue, window)
    dialog.show()
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while dialog.plan_task.is_running and time.monotonic() < deadline:
        application.processEvents()
        time.sleep(0.05)
    application.processEvents()
    wait_for_background_work()
    text = dialog.message.text()
    dialog.close()
    window.queue.cancel_all()
    window.close()
    shutil.rmtree(folder, ignore_errors=True)
    if dialog.plan is None:
        raise RuntimeError(text)
    return text


CHECKS: dict[str, Callable[[], str]] = {
    "qt": check_qt,
    "libmpv": check_mpv,
    "stretch": check_stretch,
    "sfizz": check_sfizz,
    "portaudio": check_portaudio,
    "ffmpeg": lambda: run_program("ffmpeg", "-hide_banner", "-version"),
    "ffprobe": lambda: run_program("ffprobe", "-hide_banner", "-version"),
    "sfizz_render": lambda: run_program("sfizz_render", "--help"),
    "uv": lambda: run_program("uv", "--version"),
    "deno": check_deno,
    "yt-dlp-js-runtime": check_yt_dlp_runtime,
    "step-modules": check_step_modules,
    "engine-scripts": check_engine_scripts,
    "engine-manifests": check_engine_manifests,
    "unpack-deb": check_unpack_deb,
    "fluidsynth": check_fluidsynth_render,
}


def run_checks(checks: dict[str, Callable[[], str]]) -> int:
    failures = 0
    for name, check in checks.items():
        try:
            print(f"ok   {name}: {check()}", flush=True)
        except Exception as error:  # every failure is reported and counted, then the next check runs
            failures += 1
            print(f"FAIL {name}: {type(error).__name__}: {error}", flush=True)
    return failures


def main(arguments: list[str]) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    root = bundle.bundle_dir()
    print(f"Zapada Studio self-test, {'installed in ' + str(root) if root else 'from a checkout'}", flush=True)
    checks = dict(CHECKS)
    if "--show-first-start" in arguments:
        checks["first-start"] = show_first_start
    if "--unpack-sample" in arguments:
        installer = Path(arguments[arguments.index("--unpack-sample") + 1])
        checks["unpack-installer"] = lambda: check_unpack_sample(installer)
    failures = run_checks(checks)
    print(f"{len(checks) - failures} of {len(checks)} checks passed", flush=True)
    return failures


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
