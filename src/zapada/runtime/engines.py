"""The AI and score engines of Zapada Studio: which interpreter and script runs each one, the environment they need
and the command line steps that launch them (separation, lyrics, Transkun and OMR).

The `ENGINES` table is the only place that says where each engine lives; all of them run with the app's interpreter
(a single Python environment, `uv sync --extra engines`, or the AI engine an installed app downloads). Without Qt or
torch: the app, the CLI and the tests import it.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import SIGNAL_EXIT_OFFSET
from zapada.files import partial_path
from zapada.progress import ProgressReporter
from zapada.runtime import addons, engine_environment, locations, processes
from zapada.runtime.processes import console_interpreter, hidden_window_options
from zapada.transcription import notes_io
from zapada.works.work import WorkPaths

# The CLI (`zapada-studio`) runs with the app's own Python: it does not depend on the script being on PATH.
CLI_PROGRAM = (console_interpreter(), "-m", "zapada")
SOURCE_DIR = Path(__file__).resolve().parents[2]
REPOSITORY_DIR = SOURCE_DIR.parent
ENGINES_DIR = REPOSITORY_DIR / "engines"

ENGINE_INTERPRETER_VARIABLE = "ZAPADA_ENGINE_PYTHON"

EXIT_SUCCESS = 0
EXIT_FAILURE = 1
EXIT_NOT_EXECUTABLE = 126
EXIT_NOT_FOUND = 127
TERMINATION_GRACE_SECONDS = 0.5
WAIT_POLL_SECONDS = 0.1

# The audio transcribe-piano-stem reads (`--audio`), and the step that writes it: the separated piano, or the mix when
# the piano plays alone (zapada.works.parts.solo_part). Without `--audio` it is the mix for a solo piano, the separated
# piano otherwise. The notes are the piano's (`piano-stem`) either way.
PIANO_AUDIO_STEM = "stem"
PIANO_AUDIO_MIX = "mix"
PIANO_AUDIO_SOURCES: dict[str, tuple[Callable[[WorkPaths], Path], str]] = {
    PIANO_AUDIO_MIX: (lambda paths: paths.audio_file, "fetch"),
    PIANO_AUDIO_STEM: (lambda paths: paths.stem_file("piano"), "separate-stems"),
}
PIANO_NOTES_SOURCE = "piano-stem"
SEPARATION_SCRIPT = "separate.py"
SEPARATION_STAGES = ("separate-stems", "curate-stems", "separate-vocals", "separate-drums", "separate-others")
# The engine each step runs in (the steps that run in the app's own process are not here). Only for diagnostics.
STAGE_ENGINES: dict[str, str] = {
    **dict.fromkeys(SEPARATION_STAGES, "separation"),
    "lyrics": "lyrics",
    "transcribe-piano-stem": "transkun",
    "import-score": "omr",
    "beats": "omr",
}
WRITE_MIDI_STEP = "write-midi"
WRITE_MIDI_FAILED = "write-midi-failed"
OMR_STATE_FOLDERS = ("config", "data", "cache", "prefs", "javacpp", "documents")
SYSTEM_TESSDATA = Path("/usr/share/tesseract-ocr/5/tessdata")


def engine_interpreter(environ: Mapping[str, str] | None = None) -> Path:
    """The engines' Python: the app's, or ENGINE_INTERPRETER_VARIABLE's if set (it runs the engines in another
    environment, and the tests use it to put in a fake engine)."""
    override = (os.environ if environ is None else environ).get(ENGINE_INTERPRETER_VARIABLE)
    return Path(override) if override else Path(console_interpreter())


@dataclass(frozen=True)
class Engine:
    """An engine: the folder of its scripts and the Python modules it needs (the `pyproject.toml` extra that installs
    them has its name). All run with the app's Python environment, each in its own subprocess (so they free the GPU
    memory when they end)."""

    directory: Path
    required_modules: tuple[str, ...]

    def interpreter(self, environ: Mapping[str, str] | None = None) -> Path:
        return engine_interpreter(environ)

    def is_available(self, environ: Mapping[str, str] | None = None) -> bool:
        """Whether the engine can run here: with another interpreter, that it exists; with the app's, that its modules
        are installed (without importing them: importing torch takes seconds)."""
        if (os.environ if environ is None else environ).get(ENGINE_INTERPRETER_VARIABLE):
            return self.interpreter(environ).is_file()
        return all(importlib.util.find_spec(module) is not None for module in self.required_modules)


ENGINES: dict[str, Engine] = {
    "transkun": Engine(ENGINES_DIR / "transkun", ("transkun", "torch")),
    "yourmt3": Engine(ENGINES_DIR / "yourmt3", ("torch", "pytorch_lightning", "transformers")),
    "pitch": Engine(ENGINES_DIR / "pitch", ("basic_pitch", "swift_f0", "onnxruntime")),
    "omr": Engine(ENGINES_DIR / "omr", ("music21", "beat_this")),
    "separation": Engine(ENGINES_DIR / "separation", ("audio_separator", "torch")),
    "lyrics": Engine(ENGINES_DIR / "lyrics", ("whisperx",)),
}


@dataclass(frozen=True)
class Invocation:
    """An order ready to launch: the full command and the environment it runs with."""

    command: list[str]
    environment: dict[str, str]


def cli_command(step: str, *arguments: str) -> list[str]:
    """The order that runs a CLI step with this same Python: `python -m zapada <step> ...`."""
    return [*CLI_PROGRAM, step, *arguments]


def prepend_path(first: Path, *others: Path, environ: Mapping[str, str] | None = None) -> str:
    """PYTHONPATH with the given folders before what was already there."""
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
    return processes.with_required_variables(base)


def script_invocation(engine_name: str, script: str, arguments: Sequence[str],
                      environment: dict[str, str] | None = None) -> Invocation:
    """A script of the engine's folder, with the table's interpreter and the AI engines' environment."""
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
    # Locations are resolved before XDG_* changes: the engine does not see the app's config.toml, only these
    # variables.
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
    return processes.with_required_variables(base)


def omr_invocation(module: str, arguments: Sequence[str]) -> Invocation:
    """An omr_tools module run with the OMR engine's interpreter and its environment."""
    return Invocation([str(ENGINES["omr"].interpreter()), "-m", f"omr_tools.{module}", *arguments], omr_environment())


def terminate_process_tree(process: subprocess.Popen, *, force: bool = False) -> None:
    """Ends the engine and every child it started (Audiveris, MuseScore, ffmpeg). On POSIX the engine leads its own
    process group, so one signal reaches all of them. On Windows it leads its own group too: the graceful request is
    CTRL_BREAK_EVENT to that group, the forceful one `taskkill /T /F` (see zapada.runtime.processes)."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        if force or not processes.request_stop(process.pid):
            processes.force_stop_tree(process.pid)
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
        # The engine leads its own process group (see terminate_process_tree).
        new_group_flag = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        process = subprocess.Popen(invocation.command, env=invocation.environment,
                                   start_new_session=sys.platform != "win32", creationflags=new_group_flag,
                                   **hidden_window_options())
    except FileNotFoundError as error:
        print(f"Not found: {invocation.command[0]}: {error}", file=sys.stderr)
        return EXIT_NOT_FOUND
    except OSError as error:
        print(f"Could not run {invocation.command[0]}: {error}", file=sys.stderr)
        return EXIT_NOT_EXECUTABLE

    def cancel(_number: int, _frame: object) -> None:
        terminate_process_tree(process)
        killer = threading.Timer(TERMINATION_GRACE_SECONDS, terminate_process_tree, (process,), {"force": True})
        killer.daemon = True
        killer.start()

    forwarded = [getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGBREAK") if hasattr(signal, name)]
    previous = {number: signal.signal(number, cancel) for number in forwarded}
    try:
        # Polled: on Windows a wait without timeout blocks in the kernel and never lets the signal handler run.
        while True:
            try:
                code = process.wait(timeout=WAIT_POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return SIGNAL_EXIT_OFFSET - code if code < 0 and sys.platform != "win32" else code


def work_argument(arguments: Sequence[str], usage: str) -> Path | None:
    """The work folder of arguments that must be exactly 1; None (with the usage on stderr) otherwise."""
    if len(arguments) != 1:
        print(f"Usage: {usage}", file=sys.stderr)
        return None
    return Path(arguments[0]).resolve()


def require_file(path: Path, first_step: str) -> bool:
    if path.is_file():
        return True
    print(f"{path} does not exist: run zapada-studio {first_step} first", file=sys.stderr)
    return False


def run_transkun_piano_stem(arguments: Sequence[str]) -> int:
    """transcribe-piano-stem: the piano's notes with Transkun and then to MIDI, over the separated piano or, with
    `--audio mix` (or by itself when the piano plays alone), over the whole mix."""
    parser = argparse.ArgumentParser(prog="transcribe-piano-stem", description="Transcribes the piano with Transkun")
    parser.add_argument("work", type=Path, help="work folder")
    parser.add_argument("--audio", choices=sorted(PIANO_AUDIO_SOURCES),
                        help="the separated piano (stem) or the whole mix (mix); by default the mix only for a solo "
                             "piano")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work.resolve())
    audio_of, first_step = PIANO_AUDIO_SOURCES[options.audio or default_piano_audio(paths)]
    audio = audio_of(paths)
    if not require_file(audio, first_step):
        return EXIT_FAILURE
    notes_file = paths.notes_file(PIANO_NOTES_SOURCE)
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    temporary_notes = partial_path(notes_file)
    try:
        code = run_invocation(script_invocation("transkun", "transcribe_audio.py",
                                                [str(audio), str(temporary_notes)]))
        if code != 0:
            return code
        os.replace(temporary_notes, notes_file)
    finally:
        temporary_notes.unlink(missing_ok=True)
    return write_midi(notes_file, paths.midi_file(PIANO_NOTES_SOURCE))


def default_piano_audio(paths: WorkPaths) -> str:
    """The mix when the piano is the work's solo part, the separated piano otherwise."""
    # Imported here: the parts come from the curation of the separation, whose modules load SciPy.
    from zapada.works.parts import find_solo_part
    solo = find_solo_part(paths.root)
    return PIANO_AUDIO_MIX if solo is not None and solo.track == "piano" else PIANO_AUDIO_STEM


def write_midi(notes_file: Path, midi_file: Path) -> int:
    """Transkun's last step: transcribe_audio.py announced it in its plan, this step reports it with the protocol."""
    reporter = ProgressReporter()
    reporter.start(WRITE_MIDI_STEP)
    try:
        notes_io.convert_notes_file_to_midi(notes_file, midi_file)
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        reporter.fail(WRITE_MIDI_STEP, WRITE_MIDI_FAILED)
        return EXIT_FAILURE
    reporter.done(WRITE_MIDI_STEP)
    print(f"Done: {midi_file} and {notes_file.name}")
    return 0


def recurates_instead(paths: WorkPaths, stage: str) -> bool:
    """Whether the curation step is done by curating again from its stored measures (CPU, seconds, no model):
    curation.json of an older format with current measures is written in the current format
    (`recuration.upgrade_outdated_curation`), which is all curate-stems needed; separate-others also only curates again
    when its Mega part is current and the step ran with an older version, whose change was the curation, not the
    separation. An explicit redo of a current separate-others still separates."""
    # Imported here: the curation loads SciPy and NumPy, and most commands do not need it.
    from zapada.separation import recuration
    from zapada.works.step_versions import STEP_VERSIONS, read_step_record

    if recuration.upgrade_outdated_curation(paths.stems_dir) and stage == "curate-stems":
        return True
    if stage != "separate-others" or not recuration.has_current_mega_part(paths.stems_dir):
        return False
    record = read_step_record(paths, stage)
    if record is not None and record.version >= STEP_VERSIONS[stage].version:
        return False
    payload = recuration.read_curation_payload(paths.curation_file)
    recuration.recurate_work(paths.stems_dir, payload.get("sensitivity", recuration.DEFAULT_SENSITIVITY))
    return True


def run_separation(stage: str, arguments: Sequence[str]) -> int:
    """separate-stems (the mix), curate-stems (the curation of its 6 tracks), separate-vocals and separate-drums
    (after the curation) and separate-others."""
    work_root = work_argument(arguments, f"{stage} <work-folder>")
    if work_root is None:
        return EXIT_FAILURE
    paths = WorkPaths(work_root)
    if stage == "separate-stems":
        if not require_file(paths.audio_file, "fetch"):
            return EXIT_FAILURE
        return run_invocation(script_invocation("separation", SEPARATION_SCRIPT,
                                                ["mix", str(paths.audio_file), str(paths.stems_dir)]))
    if not require_file(paths.stems_manifest_file, "separate-stems"):
        return EXIT_FAILURE
    if stage in ("curate-stems", "separate-others") and recurates_instead(paths, stage):
        return EXIT_SUCCESS
    if stage == "curate-stems":
        if not require_file(paths.audio_file, "fetch"):
            return EXIT_FAILURE
        return run_invocation(script_invocation("separation", SEPARATION_SCRIPT,
                                                ["curate", str(paths.audio_file), str(paths.stems_dir)]))
    return run_invocation(script_invocation("separation", SEPARATION_SCRIPT,
                                            [stage.removeprefix("separate-"), str(paths.stems_dir)]))


def parse_lyrics_arguments(arguments: Sequence[str]) -> argparse.Namespace | None:
    """The arguments of the lyrics command, or None (after printing the usage) when they are not valid."""
    parser = argparse.ArgumentParser(prog="lyrics", add_help=False, exit_on_error=False)
    parser.add_argument("work_folder")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provided", action="store_true")
    mode.add_argument("--realign-verse", action="append",
                      type=lambda text: int(text) if text.isdigit() else parser.error(text))
    parser.add_argument("--replace-edited", action="store_true")
    try:
        return parser.parse_args(arguments)
    except (argparse.ArgumentError, SystemExit):
        print("Usage: lyrics <work-folder> [--provided | --realign-verse <n> ...] [--replace-edited]",
              file=sys.stderr)
        return None


def run_lyrics(arguments: Sequence[str]) -> int:
    """lyrics: the lead vocals' lyrics with WhisperX large-v3. No
    network: HF_HUB_OFFLINE uses only models already in the cache;
    the alignment model of each language is downloaded once from its official origin, verified by sha256, into
    ZAPADA_ALIGN_MODELS (zapada.lyrics)."""
    parsed = parse_lyrics_arguments(arguments)
    if parsed is None:
        return EXIT_FAILURE
    work_root = Path(arguments[0]).resolve()
    paths = WorkPaths(work_root)
    # Only the separation is required here: whether there are lead vocals to read (or the stage does not apply) is
    # decided by the engine with the planner's rule.
    if not require_file(paths.stems_manifest_file, "separate-stems"):
        return EXIT_FAILURE
    environment = model_environment()
    environment["HF_HUB_OFFLINE"] = "1"
    return run_invocation(script_invocation("lyrics", "transcribe_lyrics.py",
                                            [str(work_root), *arguments[1:]], environment))


def run_import_score(arguments: Sequence[str]) -> int:
    """import-score: a score (PDF, image or digital notation) to MusicXML, MIDI, notes.json and PDF."""
    if len(arguments) < 2:
        print("Usage: import-score <file> <output-folder> [--work-folder]", file=sys.stderr)
        return EXIT_FAILURE
    return run_invocation(omr_invocation("import_score", arguments))


def run_beats(arguments: Sequence[str]) -> int:
    """beats: the beats and downbeats of audio.wav (Beat This) in analysis/beats.json."""
    if not arguments:
        print("Usage: beats <work-folder>", file=sys.stderr)
        return EXIT_FAILURE
    return run_invocation(omr_invocation("beats_cli", arguments))


def run_export_score(arguments: Sequence[str]) -> int:
    """export-score: the scores of a work, engraved again from its notes (or its imported score), as PDF and
    MusicXML."""
    if not arguments:
        print("Usage: export-score <work-folder> --output-dir <folder> --name <name> [options]", file=sys.stderr)
        return EXIT_FAILURE
    return run_invocation(omr_invocation("export_cli", arguments))


def run_score(arguments: Sequence[str]) -> int:
    """score: notes.json to a draft MusicXML and PDF."""
    if not arguments:
        print("Usage: score <work-folder> [source]", file=sys.stderr)
        return EXIT_FAILURE
    return run_invocation(omr_invocation("score_cli", arguments))
