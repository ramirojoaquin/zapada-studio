"""Step analyze-track: the CQT spectrogram of one separated track (docs/formats.md,
"analysis/tracks/<track>/cqt.json"). The pipeline computes all the tracks with `analyze-tracks`; this one is for a
single track by hand.

`zapada-studio analyze-track <work> --track <track> [--force]` computes it like `analyze` does for the mix, in
`analysis/tracks/<track>/`, and records in its cqt.json the audio file it came from. If that file has not changed
since the last time, it does nothing (unless `--force`).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from zapada.audio import analyze
from zapada.audio.track_peaks import source_stamp
from zapada.audio.track_spectrogram import (
    TrackSpectrogramStatus,
    track_audio_files,
    track_spectrogram_dir,
    track_spectrogram_status,
)
from zapada.errors import CodedError, run_cli
from zapada.progress import ProgressReporter
from zapada.works.stages import TRACK_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

TRACK_MISSING_ERROR = "track-audio-missing"


def analyze_track(paths: WorkPaths, track: str, reporter: ProgressReporter, is_forced: bool = False) -> bool:
    """Computes the spectrogram of `track`; returns False if the one on disk was still valid and nothing was done.
    Raises CodedError (TRACK_MISSING_ERROR) if the work has no audio file for that track."""
    reporter.plan(analyze.build_plan(TRACK_ANALYSIS_STAGE))
    with reporter.step("read-audio"):
        audio_files = track_audio_files(paths)
        status = track_spectrogram_status(paths, track, audio_files)
        if status == TrackSpectrogramStatus.NO_AUDIO:
            raise CodedError(TRACK_MISSING_ERROR, track=track)
    if status == TrackSpectrogramStatus.READY and not is_forced:
        reporter.up_to_date("cqt")
        reporter.up_to_date("write-tiles")
        return False
    audio_file = audio_files[track]
    analyze.analyze_audio(audio_file, track_spectrogram_dir(paths, track), reporter, source_stamp(paths, audio_file))
    return True


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=TRACK_ANALYSIS_STAGE,
                                     description="CQT spectrogram of a separated track, on request")
    parser.add_argument("work_dir", type=Path, help="work folder")
    parser.add_argument("--track", required=True, help="the track (as in the mixer: bass, other/organ, ...)")
    parser.add_argument("--force", action="store_true", help="computes it even if the saved one is still valid")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    if not analyze_track(paths, options.track, ProgressReporter(), options.force):
        print(f"Spectrogram of {options.track}: the saved one is still valid", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
