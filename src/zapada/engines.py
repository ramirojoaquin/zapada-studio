"""Los motores de IA y de partituras de Zapada Studio: qué intérprete y qué script corre cada uno, el entorno que
necesitan y los pasos de la línea de comandos que los lanzan (separación, letra, Transkun y OMR).

La tabla `ENGINES` es el único lugar que dice dónde vive el intérprete de cada motor: el `.venv` de su carpeta en
`engines/` o, para separación, CLAP y letra (que todavía usan entornos externos), el que indican ZAPADA_SEPARATION_PYTHON,
ZAPADA_TAGGING_PYTHON y ZAPADA_LYRICS_PYTHON. Sin Qt ni torch: lo importan la app, el CLI y las pruebas.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from zapada import locations, notes_io
from zapada.progress import ProgressReporter

# El CLI (`zapada-studio`) se lanza con el mismo Python que la app: no depende de que el script esté en el PATH.
CLI_PROGRAM = (sys.executable, "-m", "zapada")
SOURCE_DIR = Path(__file__).resolve().parents[1]
REPOSITORY_DIR = SOURCE_DIR.parent
ENGINES_DIR = REPOSITORY_DIR / "engines"

EXIT_FAILURE = 1
EXIT_NOT_EXECUTABLE = 126
EXIT_NOT_FOUND = 127
# Convención de los intérpretes de comandos: un proceso que murió por una señal sale con 128 más su número.
SIGNAL_EXIT_OFFSET = 128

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


def venv_python(venv_directory: Path) -> Path:
    """El intérprete de un entorno virtual: bin/python en Linux y macOS, Scripts/python.exe en Windows."""
    if sys.platform == "win32":
        return venv_directory / "Scripts" / "python.exe"
    return venv_directory / "bin" / "python"


@dataclass(frozen=True)
class Engine:
    """Un motor: la carpeta de sus scripts, el intérprete por omisión y la variable del entorno que lo reemplaza."""

    directory: Path
    default_interpreter: Path
    interpreter_variable: str | None = None

    def interpreter(self, environ: Mapping[str, str] | None = None) -> Path:
        override = (os.environ if environ is None else environ).get(self.interpreter_variable or "")
        return Path(override) if override else self.default_interpreter

    def is_available(self, environ: Mapping[str, str] | None = None) -> bool:
        """Si el intérprete del motor existe en esta máquina (en cualquier sistema: la ruta sale de `interpreter`)."""
        return self.interpreter(environ).is_file()


def own_venv_engine(name: str, interpreter_variable: str | None = None) -> Engine:
    """Un motor con el `.venv` de su carpeta; `interpreter_variable` lo reemplaza por el intérprete de otro entorno."""
    directory = ENGINES_DIR / name
    return Engine(directory, venv_python(directory / ".venv"), interpreter_variable)


ENGINES: dict[str, Engine] = {
    "transkun": own_venv_engine("transkun"),
    "yourmt3": own_venv_engine("yourmt3"),
    "pitch": own_venv_engine("pitch"),
    "omr": own_venv_engine("omr"),
    "separation": own_venv_engine("separation", "ZAPADA_SEPARATION_PYTHON"),
    "tagging": own_venv_engine("separation", "ZAPADA_TAGGING_PYTHON"),
    "lyrics": own_venv_engine("lyrics", "ZAPADA_LYRICS_PYTHON"),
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
    """El entorno de los motores de IA: el paquete zapada en PYTHONPATH, sin avisos, y las cachés de modelos
    compartidas: cada ubicación de zapada.locations va en su variable ZAPADA_* (más HF_HOME y TORCH_HOME), así los motores
    leen la misma configuración que la app."""
    base = dict(os.environ if environ is None else environ)
    base["PYTHONPATH"] = prepend_path(SOURCE_DIR, environ=base)
    base["PYTHONWARNINGS"] = "ignore"
    base.update(locations.environment_for_engines(base))
    return base


def script_invocation(engine_name: str, script: str, arguments: Sequence[str],
                      environment: dict[str, str] | None = None) -> Invocation:
    """Un script de la carpeta del motor, con el intérprete de la tabla y el entorno de los motores de IA."""
    engine = ENGINES[engine_name]
    return Invocation([str(engine.interpreter()), str(engine.directory / script), *arguments],
                      model_environment() if environment is None else environment)


def prepare_omr_state() -> Path:
    """Crea la carpeta de estado del motor OMR, donde quedan todo lo que escriben Audiveris, la JVM, Qt y MuseScore, y
    le da a Qt un user-dirs.dirs que apunta adentro (si no crea ~/Documents)."""
    state = ENGINES["omr"].directory / "state"
    for name in OMR_STATE_FOLDERS:
        (state / name).mkdir(parents=True, exist_ok=True)
    documents = state / "documents"
    (state / "config" / "user-dirs.dirs").write_text(
        f'XDG_DOCUMENTS_DIR="{documents}"\nXDG_DOWNLOAD_DIR="{documents}"\nXDG_DESKTOP_DIR="{documents}"\n',
        encoding="utf-8")
    return state


def omr_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """El entorno común de import-score, score y set-tempo: Audiveris, la JVM, Qt y MuseScore escriben dentro del motor.
    Audiveris pide el motor legacy de Tesseract: el eng.traineddata completo va en vendor/tessdata
    (`zapada-studio install-tessdata`); si falta se usa el del sistema, que solo trae LSTM y lo deja sin leer texto."""
    directory = ENGINES["omr"].directory
    state = prepare_omr_state()
    base = dict(os.environ if environ is None else environ)
    # Las ubicaciones se resuelven antes de cambiar XDG_*: el motor no ve el config.toml de la app, solo estas variables.
    base.update(locations.environment_for_engines(base))
    base["PYTHONPATH"] = prepend_path(directory, SOURCE_DIR, environ=base)
    base["XDG_CONFIG_HOME"] = str(state / "config")
    base["XDG_DATA_HOME"] = str(state / "data")
    base["XDG_CACHE_HOME"] = str(state / "cache")
    base["JAVA_TOOL_OPTIONS"] = (f"-Djava.util.prefs.userRoot={state / 'prefs'} "
                                 f"-Dorg.bytedeco.javacpp.cachedir={state / 'javacpp'}")
    vendored_tessdata = directory / "vendor" / "tessdata"
    if (vendored_tessdata / "eng.traineddata").is_file():
        base.setdefault("TESSDATA_PREFIX", str(vendored_tessdata))
    elif SYSTEM_TESSDATA.is_dir():
        base.setdefault("TESSDATA_PREFIX", str(SYSTEM_TESSDATA))
    base["QT_QPA_PLATFORM"] = "offscreen"
    return base


def omr_invocation(module: str, arguments: Sequence[str]) -> Invocation:
    """Un módulo de omr_tools corrido con el intérprete del motor OMR y su entorno."""
    return Invocation([str(ENGINES["omr"].interpreter()), "-m", f"omr_tools.{module}", *arguments], omr_environment())


def run_invocation(invocation: Invocation) -> int:
    """Corre la orden con la salida heredada y devuelve su código de salida. La cola de la app cancela un paso con
    SIGTERM: se reenvía al motor y se espera a que termine, así no queda un proceso huérfano en la GPU. Un motor
    que no se puede lanzar sale con 127 (no existe) o 126 (no se puede ejecutar), como un intérprete de comandos.
    En Windows no hay SIGTERM entre procesos: la cancelación termina al CLI, y con él, a su hijo por el trabajo."""
    try:
        process = subprocess.Popen(invocation.command, env=invocation.environment)
    except FileNotFoundError as error:
        print(f"No se encontró {invocation.command[0]}: {error}", file=sys.stderr)
        return EXIT_NOT_FOUND
    except OSError as error:
        print(f"No se pudo ejecutar {invocation.command[0]}: {error}", file=sys.stderr)
        return EXIT_NOT_EXECUTABLE
    forwarded = [getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGBREAK") if hasattr(signal, name)]
    previous = {number: signal.signal(number, lambda _number, _frame: process.terminate()) for number in forwarded}
    try:
        code = process.wait()
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return SIGNAL_EXIT_OFFSET - code if code < 0 and sys.platform != "win32" else code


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


def run_lyrics(arguments: Sequence[str]) -> int:
    """lyrics: la letra de la voz principal con WhisperX large-v3, en su entorno (CUDA 12) sin
    modificarlo. Sin red: HF_HUB_OFFLINE usa solo modelos ya descargados en la caché; el modelo de alineación de cada
    idioma se baja una vez de su origen oficial, verificado por sha256, a ZAPADA_ALIGN_MODELS (zapada.lyrics)."""
    work_root = work_argument(arguments, "lyrics <carpeta-obra>")
    if work_root is None:
        return EXIT_FAILURE
    if not require_file(work_root / "Transcripcion" / "stems" / "lead_vocals.flac", "separate-vocals"):
        return EXIT_FAILURE
    environment = model_environment()
    environment["HF_HUB_OFFLINE"] = "1"
    return run_invocation(script_invocation("lyrics", "transcribe_lyrics.py", [str(work_root)], environment))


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
