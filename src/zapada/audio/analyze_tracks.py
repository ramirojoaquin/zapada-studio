"""Step analyze-tracks: the CQT spectrogram of every kept track of a separated work, in one batch process
(docs/formats.md, "analysis/tracks/<track>/cqt.json").

It runs after the separation and its curation, like the notes of the tracks. The tracks whose spectrogram is missing or
was made from audio that changed since are computed in parallel (a pool of worker processes that import the CQT code
once and keep it for every track they take), up to the CPU threads of Settings (`device.cpu_thread_count`). The
spectrograms of tracks that are no longer part of the work (the curation discarded them) are deleted. With nothing to
do it ends at once, so the app can ask for it every time the curation changes. `zapada-studio analyze-tracks <work>
[--force]`; the single-track command `analyze-track` stays for working on one track by hand.
"""
from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import shutil
import sys
from collections.abc import Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from pathlib import Path

from zapada.audio.track_spectrogram import (
    TRACKS_FOLDER,
    TrackSpectrogramStatus,
    spectrogram_tracks,
    track_audio_files,
    track_spectrogram_dir,
    track_spectrogram_status,
)
from zapada.errors import CodedError, run_cli
from zapada.progress import CPU_DEVICE, PlannedStep, ProgressReporter
from zapada.runtime.device import cpu_thread_count
from zapada.works.stages import TRACKS_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

STEP = "cqt"
FAILED_ERROR = "track-spectrogram-failed"
PLAN = (PlannedStep(STEP, 12, TRACKS_ANALYSIS_STAGE),)


def pending_tracks(paths: WorkPaths, is_forced: bool = False) -> list[str]:
    """The tracks of the work whose spectrogram must be computed now: all of them if `is_forced`, otherwise those that
    have none or whose audio changed. Raises CodedError if tracks.json or curation.json are broken."""
    audio_files = track_audio_files(paths)
    return [node.id for node in spectrogram_tracks(paths)
            if is_forced or track_spectrogram_status(paths, node.id, audio_files) != TrackSpectrogramStatus.READY]


def prune_track_spectrograms(paths: WorkPaths, kept_tracks: Iterable[str]) -> list[Path]:
    """Deletes the folders of `analysis/tracks/` of tracks that are not in `kept_tracks` any more; returns them. It is
    a cache, so nothing is backed up."""
    root = paths.analysis_dir / TRACKS_FOLDER
    if not root.is_dir():
        return []
    kept = {track_spectrogram_dir(paths, track) for track in kept_tracks}
    removed = [folder for folder in sorted(root.iterdir()) if folder.is_dir() and folder not in kept]
    for folder in removed:
        shutil.rmtree(folder)
    return removed


def compute_track(work_root: str, track: str, is_forced: bool) -> None:
    """What a worker process does for one track. Imported here, not at the top, so the process that only plans does
    not load the CQT code."""
    from zapada.audio.analyze_track import analyze_track
    with open(os.devnull, "w", encoding="utf-8") as discarded:
        analyze_track(WorkPaths(Path(work_root)), track, ProgressReporter(discarded), is_forced)


def analyze_tracks(paths: WorkPaths, reporter: ProgressReporter, is_forced: bool = False,
                   workers: int | None = None) -> list[str]:
    """Computes the missing or outdated spectrograms and prunes the ones of discarded tracks; returns the tracks it
    computed. Raises CodedError (FAILED_ERROR, with the tracks that failed) after trying all of them if any failed."""
    reporter.plan(PLAN)
    pending = pending_tracks(paths, is_forced)
    kept = [node.id for node in spectrogram_tracks(paths)]
    for folder in prune_track_spectrograms(paths, kept):
        logger.info("Spectrogram of a track that left the work removed: %s", folder)
    if not pending:
        reporter.up_to_date(STEP)
        return []
    count = max(1, min(workers or cpu_thread_count(), len(pending)))
    failed: dict[str, str] = {}
    reporter.device(STEP, CPU_DEVICE)
    with reporter.step(STEP):
        reporter.update(STEP, 0, len(pending), "tracks")
        with ProcessPoolExecutor(max_workers=count, mp_context=multiprocessing.get_context("spawn")) as pool:
            running: dict[Future, str] = {pool.submit(compute_track, str(paths.root), track, is_forced): track
                                          for track in pending}
            done_count = 0
            while running:
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    track = running.pop(future)
                    error = future.exception()
                    if error is not None:
                        logger.error("Spectrogram of %s failed: %s", track, error)
                        failed[track] = str(error)
                    done_count += 1
                    reporter.update(STEP, done_count, len(pending), "tracks")
    if failed:
        raise CodedError(FAILED_ERROR, "\n".join(f"{track}: {message}" for track, message in failed.items()),
                         tracks=", ".join(failed))
    return pending


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=TRACKS_ANALYSIS_STAGE,
                                     description="CQT spectrogram of every separated track of a work")
    parser.add_argument("work_dir", type=Path, help="work folder")
    parser.add_argument("--force", action="store_true", help="computes them all even if the saved ones are valid")
    parser.add_argument("--workers", type=int, default=None, help="tracks computed at once (default: the CPU threads)")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    computed = analyze_tracks(paths, ProgressReporter(), options.force, options.workers)
    print(f"Spectrograms computed: {len(computed)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
