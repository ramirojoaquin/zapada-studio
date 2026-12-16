"""OpenUtau-Chiaki's command line with the CHiAKi voice: the sung score as an OpenUtau project, its phonemes and its
render to a WAV (docs/formats.md, "Sung lyrics").

The program and the voice are the add-on `openutau` (`zapada.runtime.addons`), downloaded on demand once the person
accepted the voice's terms. It runs on the processor: CHiAKi needs no graphics card. Each call is one process that
answers with one JSON object on stdout; OpenUtau's own files (settings, logs, caches) go to the scratch folder of the
run, never to the person's home. Without Qt.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import addons
from zapada.runtime.processes import hidden_window_options
from zapada.singing.sung_score import SungNote

logger = logging.getLogger(__name__)

# The project's clock: 120 quarter notes per minute at OpenUtau's 480 ticks per quarter note, so a second is 960 ticks.
PROJECT_BPM = 120
TICKS_PER_SECOND = 960
# The silence OpenUtau's `ustx` command puts before the first note of a score: the render starts that much earlier.
TEMPLATE_LEAD_TICKS = 1920
LEAD_SECONDS = TEMPLATE_LEAD_TICKS / TICKS_PER_SECOND
# The steps the voice's readme recommends, and a fixed seed so the same score always sings the same.
ACOUSTIC_STEPS = 20
VARIANCE_STEPS = 40
PITCH_STEPS = 10
SEED = 1
# What OpenUtau logs (with --verbose) each time it finishes a phrase: the progress of a render.
PHRASE_RENDERED = "Phrase rendered."

PhraseCallback = Callable[[int], None]


@dataclass(frozen=True)
class OpenUtauProgram:
    cli: Path
    voice: Path


def find_program(environ: Mapping[str, str] | None = None) -> OpenUtauProgram:
    """OpenUtau-Chiaki's command line and the CHiAKi voice next to it; `singing-voice-missing` if they are not
    installed."""
    cli = addons.find_openutau(environ)
    voice = cli.parent / addons.CHIAKI_FOLDER if cli is not None else None
    if cli is None or voice is None or not (voice / "character.yaml").is_file():
        raise CodedError("singing-voice-missing")
    return OpenUtauProgram(cli, voice)


def score_document(notes: Sequence[SungNote], voice: Path, phonemizer: str) -> dict:
    """The score in the JSON of OpenUtau's `ustx` command: each note with its lyric, MIDI pitch and length in ticks, and
    a rest for each silence, all from the start of the work (OpenUtau adds TEMPLATE_LEAD_TICKS before)."""
    items: list = []
    cursor = 0
    for note in notes:
        start = max(round(note.start * TICKS_PER_SECOND), cursor)
        end = round(note.end * TICKS_PER_SECOND)
        if end <= start:
            continue
        if start > cursor:
            items.append({"rest": start - cursor})
        items.append([note.lyric, note.pitch, end - start])
        cursor = end
    return {"bpm": PROJECT_BPM, "singer": str(voice), "phonemizer": phonemizer, "notes": items}


def confined_environment(base: Mapping[str, str], scratch: Path) -> dict[str, str]:
    """The environment of OpenUtau with its home and its data, settings and cache folders inside `scratch`: it keeps
    there what it would leave in the person's home (its settings folder, the ONNX Runtime caches)."""
    home = scratch / "home"
    environment = dict(base)
    environment.update(HOME=str(home), USERPROFILE=str(home), XDG_DATA_HOME=str(home / "data"),
                       XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
                       XDG_STATE_HOME=str(home / "state"), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    for folder in ("data", "config", "cache", "state"):
        (home / folder).mkdir(parents=True, exist_ok=True)
    return environment


def last_json_object(text: str) -> dict | None:
    """The JSON object on the last line of `text`, or None."""
    lines = text.strip().splitlines()
    try:
        value = json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def read_reply(stdout: str, stderr: str, exit_code: int, command: str) -> dict:
    """The JSON object a command answers with on stdout; `singing-render-failed` with OpenUtau's message (the last
    line of stderr on a failure) if it failed."""
    reply = last_json_object(stdout)
    if exit_code == 0 and reply is not None and reply.get("ok") is True:
        return reply
    failure = last_json_object(stderr) or reply or {}
    error = failure.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    raise CodedError("singing-render-failed", message or "\n".join(stderr.strip().splitlines()[-3:]),
                     command=command, exit_code=exit_code)


class OpenUtauRunner:
    """Runs OpenUtau's commands on the CPU with the CHiAKi voice, its files kept in `scratch`."""

    def __init__(self, program: OpenUtauProgram, scratch: Path) -> None:
        self.program = program
        self.scratch = scratch
        self.environment = confined_environment(os.environ, scratch)

    def _options(self, phonemizer: str) -> list[str]:
        return ["--singer", str(self.program.voice), "--phonemizer", phonemizer, "--prefs", "default",
                "--cache-dir", str(self.scratch / "cache")]

    def _run(self, command: str, arguments: list[str], on_line: Callable[[str], None] | None = None) -> dict:
        try:
            process = subprocess.Popen([str(self.program.cli), command, *arguments], stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                                       encoding="utf-8", errors="replace", env=self.environment, cwd=self.scratch,
                                       **hidden_window_options())
        except OSError as error:
            raise CodedError("singing-render-failed", str(error), command=command, exit_code=-1) from error
        errors: list[str] = []

        def read_errors() -> None:
            for line in process.stderr:
                errors.append(line)
                if on_line is not None:
                    on_line(line)

        reader = threading.Thread(target=read_errors, daemon=True)
        reader.start()
        try:
            stdout = process.stdout.read()
            exit_code = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join()
        return read_reply(stdout, "".join(errors), exit_code, command)

    def write_project(self, score: dict, project: Path) -> None:
        score_file = self.scratch / "score.json"
        score_file.write_text(json.dumps(score, ensure_ascii=False), encoding="utf-8")
        self._run("ustx", [str(score_file), "--out", str(project), "--prefs", "default"])

    def phonemize(self, project: Path, phonemizer: str) -> dict:
        return self._run("phonemize", [str(project), *self._options(phonemizer), "--allow-errors"])

    def render(self, project: Path, phonemizer: str, output: Path, on_phrase: PhraseCallback) -> dict:
        """Renders the project to a mono WAV, with the voice's own pitch on each phrase; `on_phrase(done)` after each
        phrase."""
        rendered = 0

        def follow(line: str) -> None:
            nonlocal rendered
            if PHRASE_RENDERED in line:
                rendered += 1
                on_phrase(rendered)

        arguments = [str(project), *self._options(phonemizer), "--out", str(output), "--runner", "cpu",
                     "--load-pitch", "untuned", "--steps", str(ACOUSTIC_STEPS), "--steps-variance",
                     str(VARIANCE_STEPS), "--steps-pitch", str(PITCH_STEPS), "--seed", str(SEED), "--allow-errors",
                     "--verbose"]
        return self._run("render", arguments, follow)


def phrase_count(reply: dict) -> int:
    return sum(len(part.get("phrases") or []) for part in reply.get("parts") or [])


def phoneme_errors(reply: dict) -> list[str]:
    """The lyrics the phonemizer could not read, one per note that failed."""
    return [str(error.get("lyric", "")) for error in reply.get("errors") or [] if isinstance(error, dict)]
