"""beats: Beat This over audio.wav, written to analysis/beats.json (contract in docs/formats.md).

Runs as a queue job (zapada-studio beats <work-folder>) in the engine environment, because the model lives there. The
metronome and the score draft read the file; the score step writes it too when it has to track and finds it missing.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from omr_tools.beats import track_beats
from zapada.errors import CodedError, run_cli
from zapada.progress import PlannedStep, ProgressReporter
from zapada.score.beat_map import write_beats_file
from zapada.works.stages import BEATS_STAGE
from zapada.works.work import WorkPaths

GROUP = BEATS_STAGE
PLAN = (PlannedStep("track-beats", 9, GROUP), PlannedStep("write-beats", 1, GROUP))


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="beats", description="Beats and downbeats of a work from its audio")
    parser.add_argument("work_dir", type=Path, help="work folder")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    if not paths.audio_file.is_file():
        raise CodedError("beats-audio-missing", path=str(paths.audio_file))
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    started = time.perf_counter()
    with reporter.step("track-beats"):
        beats, downbeats = track_beats(
            paths.audio_file, lambda device, is_fallback: reporter.device("track-beats", device, is_fallback))
    if len(beats) < 2:
        raise CodedError("beats-not-found")
    with reporter.step("write-beats"):
        write_beats_file(paths.beats_file, beats, downbeats)
    print(f"Beats: {len(beats)} beats, {len(downbeats)} downbeats, {time.perf_counter() - started:.1f} s",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
