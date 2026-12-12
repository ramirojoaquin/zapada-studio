"""`self-test`: the smoke check of an installed app, without a window (QT_QPA_PLATFORM=offscreen). It opens Qt, loads
libmpv, Rubber Band, sfizz and PortAudio, runs ffmpeg, ffprobe, fluidsynth (a short MIDI to WAV with the bundled
soundfont) and sfizz_render, and in an installed app fails if any of them was found outside the installation (a system
libmpv, say). One line per check; the exit code is the number of failed checks.

    python -m zapada.app.self_test [--show-first-start]

`--show-first-start` also opens the main window and the first start window with its plan (the plan only looks at the
graphics card and the disk; the download is not started) and prints the window's text.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import mido

from zapada.audio import rubberband, sfizz_library, soundfont
from zapada.runtime import bundle
from zapada.runtime.processes import hidden_window_options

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


def check_rubberband() -> str:
    rubberband.load_library()
    loaded = loaded_library_path("librubberband")
    if loaded:
        inside_bundle(loaded)
    return loaded or "loaded"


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
    "rubberband": check_rubberband,
    "sfizz": check_sfizz,
    "portaudio": check_portaudio,
    "ffmpeg": lambda: run_program("ffmpeg", "-hide_banner", "-version"),
    "ffprobe": lambda: run_program("ffprobe", "-hide_banner", "-version"),
    "sfizz_render": lambda: run_program("sfizz_render", "--help"),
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
    failures = run_checks(checks)
    print(f"{len(checks) - failures} of {len(checks)} checks passed", flush=True)
    return failures


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
