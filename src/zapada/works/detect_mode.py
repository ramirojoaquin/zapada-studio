"""Detects a work's mode (solo piano, band or orchestra) and saves it in obra.json. Contract in docs/formats.md.

It runs as a queue job (zapada-studio detect-mode <work-folder>). First CLAP listens to 6 windows of the piece
(engines/separation, audio-tagging environment). Only if CLAP sees solo piano is a short stretch separated with
BS-Roformer-SW (audio-separation environment) to confirm it with the energy per track. The rule is modes.decide_mode;
CLAP is used only for this, not for transcribing.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import soundfile

from zapada.errors import CodedError, ErrorInfo, run_cli, tail_lines
from zapada.progress import PlannedStep, ProgressReporter, parse_line
from zapada.runtime import engines
from zapada.works.modes import ModeChoice, decide_mode, needs_stem_check, stem_shares
from zapada.works.pipeline import record_mode
from zapada.works.stages import DETECT_MODE_STAGE
from zapada.works.work import WorkPaths

# Length of the stretch separated to confirm solo piano: enough for the energy ratio and it costs a quarter of the time
# of a short work (docs/app.md).
EXCERPT_SECONDS = 20.0
GROUP = DETECT_MODE_STAGE
PLAN = (PlannedStep("listen", 3, GROUP), PlannedStep("check-stems", 4, GROUP), PlannedStep("decide", 1, GROUP))

EngineRunner = Callable[[engines.Invocation], None]


def run_engine(invocation: engines.Invocation) -> None:
    """Runs a separation engine command. A failure the engine reported with the protocol keeps its code (insufficient
    GPU memory, no GPU); any other is detection-failed with the tail of its output."""
    try:
        result = subprocess.run(invocation.command, env=invocation.environment, capture_output=True, text=True,
                                check=False)
    except OSError as error:
        raise CodedError("detection-failed", str(error)) from error
    if result.returncode == 0:
        return
    failure: ErrorInfo | None = None
    for line in result.stdout.splitlines():
        event = parse_line(line)
        if event is not None and event["event"] == "fail":
            failure = ErrorInfo.from_payload(event.get("error"))
    if failure:
        raise CodedError(failure.code, failure.detail, **failure.params)
    raise CodedError("detection-failed", tail_lines(result.stderr + result.stdout, 5), exit_code=result.returncode)


def excerpt_start(duration: float) -> float:
    """Start of the stretch to separate: the center of the piece (a piece shorter than the stretch uses it from the
    start)."""
    return max(0.0, (duration - EXCERPT_SECONDS) / 2)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("detection-failed", f"no se pudo leer {path.name}: {error}") from error


def detect_mode(paths: WorkPaths, reporter: ProgressReporter, engine: EngineRunner = run_engine) -> ModeChoice:
    """Measures, decides and saves the work's mode. Returns what it decided."""
    reporter.plan(PLAN)
    with tempfile.TemporaryDirectory(prefix="zapada-detect-") as scratch:
        scratch_dir = Path(scratch)
        with reporter.step("listen"):
            clap_file = scratch_dir / "clap.json"
            engine(engines.clap_invocation(paths.audio_file, clap_file))
            clap = {group: float(value) for group, value in read_json(clap_file)["scores"].items()}
        shares = None
        if needs_stem_check(clap):
            with reporter.step("check-stems"):
                excerpt_file = scratch_dir / "excerpt.json"
                duration = soundfile.info(str(paths.audio_file)).duration
                engine(engines.excerpt_invocation(paths.audio_file, f"{excerpt_start(duration):.2f}",
                                                  f"{EXCERPT_SECONDS:.2f}", excerpt_file))
                shares = stem_shares({name: float(value) for name, value in read_json(excerpt_file)["energy"].items()})
        else:
            reporter.skip("check-stems")
        with reporter.step("decide"):
            choice = decide_mode(clap, shares)
            record_mode(paths, choice)
    return choice


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="detect-mode", description="Detecta el modo de una obra")
    parser.add_argument("work", type=Path, help="Carpeta de la obra")
    parsed = parser.parse_args(arguments)
    paths = WorkPaths(parsed.work.expanduser().resolve())
    choice = detect_mode(paths, ProgressReporter())
    print(f"Modo detectado: {choice.value} (dudoso: {choice.doubtful}), puntajes {choice.scores}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
