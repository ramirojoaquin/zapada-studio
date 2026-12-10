"""Los motores de IA y de partituras de Zapada Studio: qué intérprete y qué script corre cada uno, el entorno que
necesitan y los pasos de la línea de comandos que los lanzan (separación, letra, Transkun y OMR).

La tabla `ENGINES` es el único lugar que dice dónde vive cada motor; todos corren con el intérprete de la app (un solo
entorno de Python, `uv sync --extra engines`). Sin Qt ni torch: lo importan la app, el CLI y las pruebas.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zapada.errors import SIGNAL_EXIT_OFFSET
from zapada.progress import ProgressReporter
from zapada.runtime import addons, engine_environment, locations
from zapada.transcription import notes_io

# El CLI (`zapada-studio`) se lanza con el mismo Python que la app: no depende de que el script esté en el PATH.
CLI_PROGRAM = (sys.executable, "-m", "zapada")
SOURCE_DIR = Path(__file__).resolve().parents[2]
REPOSITORY_DIR = SOURCE_DIR.parent
ENGINES_DIR = REPOSITORY_DIR / "engines"

ENGINE_INTERPRETER_VARIABLE = "ZAPADA_ENGINE_PYTHON"

EXIT_FAILURE = 1
EXIT_NOT_EXECUTABLE = 126
EXIT_NOT_FOUND = 127
TERMINATION_GRACE_SECONDS = 10.0

TRANSKUN_SOURCES = {
    "audio": ("Transcripcion/audio.wav", "fetch"),
    "piano-stem": ("Transcripcion/stems/piano.flac", "separate-stems"),
}
SEPARATION_SCRIPT = "separate.py"
SEPARATION_STAGES = ("separate-stems", "separate-vocals", "separate-drums", "separate-others")
WRITE_MIDI_STEP = "write-midi"
WRITE_MIDI_FAILED = "write-midi-failed"
OMR_STATE_FOLDERS = ("config", "data", "cache", "prefs", "javacpp", "documents")
SYSTEM_TESSDATA = Path("/usr/share/tesseract-ocr/5/tessdata")


def engine_interpreter(environ: Mapping[str, str] | None = None) -> Path:
    """El Python de los motores: el de la app, o el de ENGINE_INTERPRETER_VARIABLE si está definida (corre los motores en
    otro entorno, y las pruebas lo usan para poner un motor de mentira)."""
    override = (os.environ if environ is None else environ).get(ENGINE_INTERPRETER_VARIABLE)
    return Path(override) if override else Path(sys.executable)


@dataclass(frozen=True)
class Engine:
    """Un motor: la carpeta de sus scripts y los módulos de Python que necesita (el extra de `pyproject.toml` que los
    instala lleva su nombre). Todos corren con el mismo entorno de Python que la app, cada uno en su propio subproceso
    (así liberan la memoria de la GPU al terminar)."""

    directory: Path
    required_modules: tuple[str, ...]

    def interpreter(self, environ: Mapping[str, str] | None = None) -> Path:
        return engine_interpreter(environ)

    def is_available(self, environ: Mapping[str, str] | None = None) -> bool:
        """Si el motor puede correr acá: con otro intérprete, que exista; con el de la app, que estén instalados sus
        módulos (sin importarlos: importar torch tarda segundos)."""
        if (os.environ if environ is None else environ).get(ENGINE_INTERPRETER_VARIABLE):
            return self.interpreter(environ).is_file()
        return all(importlib.util.find_spec(module) is not None for module in self.required_modules)


ENGINES: dict[str, Engine] = {
    "transkun": Engine(ENGINES_DIR / "transkun", ("transkun", "torch")),
    "yourmt3": Engine(ENGINES_DIR / "yourmt3", ("torch", "pytorch_lightning", "transformers")),
    "pitch": Engine(ENGINES_DIR / "pitch", ("basic_pitch", "swift_f0", "onnxruntime")),
    "omr": Engine(ENGINES_DIR / "omr", ("music21", "beat_this")),
    "separation": Engine(ENGINES_DIR / "separation", ("audio_separator", "torch")),
    "tagging": Engine(ENGINES_DIR / "separation", ("transformers", "torch")),
    "lyrics": Engine(ENGINES_DIR / "lyrics", ("whisperx",)),
}


@dataclass(frozen=True)
class Invocation:
    """Una orden lista para lanzar: el comando completo y el entorno con el que corre."""

    command: list[str]
    environment: dict[str, str]


def cli_command(step: str, *arguments: str) -> list[str]:
    """La orden que corre un paso del CLI con este mismo Python: `python -m zapada <paso> ...`."""
    return [*CLI_PROGRAM, step, *arguments]


def prepend_path(first: Path, *others: Path, environ: Mapping[str, str] | None = None) -> str:
    """PYTHONPATH con las carpetas dadas al principio de lo que ya había."""
    existing = (os.environ if environ is None else environ).get("PYTHONPATH")
    return os.pathsep.join(filter(None, (*map(str, (first, *others)), existing)))


def model_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment of the AI engines: the zapada package first on PYTHONPATH and the downloaded AI engine (an
    installed app) last, no warnings, and the shared model caches: each location of zapada.runtime.locations goes in
    its ZAPADA_* variable (plus HF_HOME and TORCH_HOME), so the engines read the same configuration as the app."""
    base = dict(os.environ if environ is None else environ)
    base["PYTHONPATH"] = engine_environment.append_engine_path(prepend_path(SOURCE_DIR, environ=base), base)
    base["PYTHONWARNINGS"] = "ignore"
    base.update(locations.environment_for_engines(base))
    return base


def script_invocation(engine_name: str, script: str, arguments: Sequence[str],
                      environment: dict[str, str] | None = None) -> Invocation:
    """Un script de la carpeta del motor, con el intérprete de la tabla y el entorno de los motores de IA."""
    engine = ENGINES[engine_name]
    return Invocation([str(engine.interpreter()), str(engine.directory / script), *arguments],
                      model_environment() if environment is None else environment)


def prepare_omr_state(environ: Mapping[str, str] | None = None) -> Path:
    """Creates the state folder of the score engine (the `omr_state` location, outside the read-only install), where
    everything Audiveris, the JVM, Qt and MuseScore write ends up, and gives Qt a user-dirs.dirs that points inside it
    (otherwise it creates ~/Documents)."""
    state = locations.omr_state_dir(environ)
    for name in OMR_STATE_FOLDERS:
        (state / name).mkdir(parents=True, exist_ok=True)
    documents = state / "documents"
    (state / "config" / "user-dirs.dirs").write_text(
        f'XDG_DOCUMENTS_DIR="{documents}"\nXDG_DOWNLOAD_DIR="{documents}"\nXDG_DESKTOP_DIR="{documents}"\n',
        encoding="utf-8")
    return state


def omr_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The common environment of import-score, score and set-tempo: Audiveris, the JVM, Qt and MuseScore write into
    the `omr_state` location. Audiveris asks for Tesseract's legacy engine: the full eng.traineddata goes in the vendor
    location (`zapada-studio install-addon audiveris` or `install-tessdata`); without it the system one is used, which
    only brings LSTM and leaves Audiveris unable to read text."""
    directory = ENGINES["omr"].directory
    base = dict(os.environ if environ is None else environ)
    state = prepare_omr_state(base)
    # Locations are resolved before XDG_* changes: the engine does not see the app's config.toml, only these variables.
    base.update(locations.environment_for_engines(base))
    base["PYTHONPATH"] = engine_environment.append_engine_path(prepend_path(directory, SOURCE_DIR, environ=base), base)
    base["XDG_CONFIG_HOME"] = str(state / "config")
    base["XDG_DATA_HOME"] = str(state / "data")
    base["XDG_CACHE_HOME"] = str(state / "cache")
    base["JAVA_TOOL_OPTIONS"] = (f"-Djava.util.prefs.userRoot={state / 'prefs'} "
                                 f"-Dorg.bytedeco.javacpp.cachedir={state / 'javacpp'}")
    vendored_tessdata = addons.find_tessdata(base)
    if vendored_tessdata is not None:
        base.setdefault("TESSDATA_PREFIX", str(vendored_tessdata))
    elif SYSTEM_TESSDATA.is_dir():
        base.setdefault("TESSDATA_PREFIX", str(SYSTEM_TESSDATA))
    base["QT_QPA_PLATFORM"] = "offscreen"
    return base


def omr_invocation(module: str, arguments: Sequence[str]) -> Invocation:
    """Un módulo de omr_tools corrido con el intérprete del motor OMR y su entorno."""
    return Invocation([str(ENGINES["omr"].interpreter()), "-m", f"omr_tools.{module}", *arguments], omr_environment())


def terminate_process_tree(process: subprocess.Popen, *, force: bool = False) -> None:
    """Ends the engine and every child it started (Audiveris, MuseScore, ffmpeg). On POSIX the engine leads its own
    process group, so one signal reaches all of them; Windows has no groups to signal, so `taskkill /T` walks the tree."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", *(["/F"] if force else [])],
                       capture_output=True, check=False)
        return
    try:
        os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        return


def run_invocation(invocation: Invocation) -> int:
    """Runs the command with inherited output and returns its exit code. The app's queue cancels a step with SIGTERM:
    it is forwarded to the engine and its whole process tree, and this waits for it to finish, so nothing is left
    orphaned on the GPU. An engine that cannot be launched exits with 127 (missing) or 126 (not executable), like a
    shell does. If the tree ignores the signal for TERMINATION_GRACE_SECONDS it is killed."""
    try:
        process = subprocess.Popen(invocation.command, env=invocation.environment, **_new_group_options())
    except FileNotFoundError as error:
        print(f"No se encontró {invocation.command[0]}: {error}", file=sys.stderr)
        return EXIT_NOT_FOUND
    except OSError as error:
        print(f"No se pudo ejecutar {invocation.command[0]}: {error}", file=sys.stderr)
        return EXIT_NOT_EXECUTABLE

    def cancel(_number: int, _frame: object) -> None:
        terminate_process_tree(process)
        killer = threading.Timer(TERMINATION_GRACE_SECONDS, terminate_process_tree, (process,), {"force": True})
        killer.daemon = True
        killer.start()

    forwarded = [getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGBREAK") if hasattr(signal, name)]
    previous = {number: signal.signal(number, cancel) for number in forwarded}
    try:
        code = process.wait()
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return SIGNAL_EXIT_OFFSET - code if code < 0 and sys.platform != "win32" else code


def _new_group_options() -> dict[str, Any]:
    """Popen options that make the engine the leader of its own process group."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def work_argument(arguments: Sequence[str], usage: str) -> Path | None:
    """La carpeta de la obra de unos argumentos que deben ser exactamente 1; None (con el uso en stderr) si no."""
    if len(arguments) != 1:
        print(f"Uso: {usage}", file=sys.stderr)
        return None
    return Path(arguments[0]).resolve()


def require_file(path: Path, first_step: str) -> bool:
    if path.is_file():
        return True
    print(f"No existe {path}: corré primero zapada-studio {first_step}", file=sys.stderr)
    return False


def run_transkun(arguments: Sequence[str]) -> int:
    """transcribe-audio y transcribe-piano-stem: audio a notas con Transkun y después a MIDI. `audio` transcribe la
    mezcla; `piano-stem`, la pista de piano que dejó la separación."""
    if not 1 <= len(arguments) <= 2:
        print("Uso: transcribe-audio <carpeta-obra> [audio|piano-stem]", file=sys.stderr)
        return EXIT_FAILURE
    work_root, source = Path(arguments[0]).resolve(), arguments[1] if len(arguments) == 2 else "audio"
    if source not in TRANSKUN_SOURCES:
        print(f"Fuente desconocida: {source}", file=sys.stderr)
        return EXIT_FAILURE
    audio_name, first_step = TRANSKUN_SOURCES[source]
    audio = work_root / audio_name
    if not require_file(audio, first_step):
        return EXIT_FAILURE
    midi_dir = work_root / "Transcripcion" / "midi"
    midi_dir.mkdir(parents=True, exist_ok=True)
    notes_file, midi_file = midi_dir / f"{source}.notes.json", midi_dir / f"{source}.mid"
    temporary_notes = midi_dir / f"{source}.notes.json.tmp"
    code = run_invocation(script_invocation("transkun", "transcribe_audio.py",
                                            [str(audio), str(temporary_notes), "--source", source]))
    if code != 0:
        return code
    os.replace(temporary_notes, notes_file)
    return write_midi(notes_file, midi_file)


def run_transkun_piano_stem(arguments: Sequence[str]) -> int:
    """transcribe-piano-stem: Transkun sobre la pista de piano separada de la obra."""
    if not arguments:
        print("Uso: transcribe-piano-stem <carpeta-obra>", file=sys.stderr)
        return EXIT_FAILURE
    return run_transkun([arguments[0], "piano-stem"])


def write_midi(notes_file: Path, midi_file: Path) -> int:
    """El último paso de Transkun: el plan lo anunció transcribe_audio.py, este paso lo informa con el protocolo."""
    reporter = ProgressReporter()
    reporter.start(WRITE_MIDI_STEP)
    try:
        notes_io.convert_notes_file_to_midi(notes_file, midi_file)
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        reporter.fail(WRITE_MIDI_STEP, WRITE_MIDI_FAILED)
        return EXIT_FAILURE
    reporter.done(WRITE_MIDI_STEP)
    print(f"Listo: {midi_file} y {notes_file.name}")
    return 0


def run_separation(stage: str, arguments: Sequence[str]) -> int:
    """separate-stems (la mezcla), separate-vocals y separate-drums (después de los stems) y separate-others."""
    work_root = work_argument(arguments, f"{stage} <carpeta-obra>")
    if work_root is None:
        return EXIT_FAILURE
    if stage == "separate-stems":
        audio = work_root / "Transcripcion" / "audio.wav"
        if not require_file(audio, "fetch"):
            return EXIT_FAILURE
        return run_invocation(script_invocation("separation", SEPARATION_SCRIPT,
                                                ["mix", str(audio), str(work_root / "Transcripcion" / "stems")]))
    stems_dir = work_root / "Transcripcion" / "stems"
    if not require_file(stems_dir / "stems.json", "separate-stems"):
        return EXIT_FAILURE
    return run_invocation(script_invocation("separation", SEPARATION_SCRIPT,
                                            [stage.removeprefix("separate-"), str(stems_dir)]))


def clap_invocation(audio: Path, output: Path) -> Invocation:
    """Las puntuaciones de CLAP (el entorno de etiquetado) de un audio, en un JSON."""
    return script_invocation("tagging", "clap_scores.py", [str(audio), str(output)])


def excerpt_invocation(audio: Path, start: str, seconds: str, output: Path) -> Invocation:
    """La energía de cada familia en un tramo del audio, separado en el entorno de separación, en un JSON."""
    return script_invocation("separation", SEPARATION_SCRIPT, ["excerpt", str(audio), start, seconds, str(output)])


def parse_lyrics_arguments(arguments: Sequence[str]) -> argparse.Namespace | None:
    """The arguments of the lyrics command, or None (after printing the usage) when they are not valid."""
    parser = argparse.ArgumentParser(prog="lyrics", add_help=False, exit_on_error=False)
    parser.add_argument("work_folder")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provided", action="store_true")
    mode.add_argument("--realign-verse", type=lambda text: int(text) if text.isdigit() else parser.error(text))
    parser.add_argument("--replace-edited", action="store_true")
    try:
        return parser.parse_args(arguments)
    except (argparse.ArgumentError, SystemExit):
        print("Uso: lyrics <carpeta-obra> [--provided | --realign-verse <n>] [--replace-edited]", file=sys.stderr)
        return None


def run_lyrics(arguments: Sequence[str]) -> int:
    """lyrics: the lead vocals' lyrics with WhisperX large-v3. No network: HF_HUB_OFFLINE uses only models already in
    the cache; the alignment model of each language is downloaded once from its official origin, verified by sha256,
    into ZAPADA_ALIGN_MODELS (zapada.lyrics)."""
    if parse_lyrics_arguments(arguments) is None:
        return EXIT_FAILURE
    work_root = Path(arguments[0]).resolve()
    if not require_file(work_root / "Transcripcion" / "stems" / "lead_vocals.flac", "separate-vocals"):
        return EXIT_FAILURE
    environment = model_environment()
    environment["HF_HUB_OFFLINE"] = "1"
    return run_invocation(script_invocation("lyrics", "transcribe_lyrics.py",
                                            [str(work_root), *arguments[1:]], environment))


def run_import_score(arguments: Sequence[str]) -> int:
    """import-score: partitura (PDF, imagen o notación digital) a MusicXML, MIDI, notes.json y PDF."""
    if len(arguments) < 2:
        print("Uso: import-score <archivo> <carpeta-salida> [--work-folder]", file=sys.stderr)
        return EXIT_FAILURE
    return run_invocation(omr_invocation("import_score", arguments))


def run_score(arguments: Sequence[str]) -> int:
    """score: notes.json a borrador MusicXML y PDF."""
    if not arguments:
        print("Uso: score <carpeta-obra> [fuente]", file=sys.stderr)
        return EXIT_FAILURE
    return run_invocation(omr_invocation("score_cli", arguments))
