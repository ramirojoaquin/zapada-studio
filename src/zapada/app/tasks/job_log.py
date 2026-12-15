"""The readable log of a long job, kept on disk (`<data>/logs/<stage>-<date>-<time>.log`, docs/formats.md): the job's
own output, its steps as they start, end or fail, the downloads in flight, the progress every few seconds and how it
ended. The job's log in memory is lost with the app; this one is what a person attaches to a problem report.

It opens the file for each write: a job lives for minutes or hours and a held handle would outlive a disk that is
gone. A write that fails is logged once and the file is given up, the job goes on.
"""
from __future__ import annotations

import itertools
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from zapada.errors import ErrorInfo
from zapada.progress import describe_event

logger = logging.getLogger(__name__)

# Every step that runs as a process is logged to disk; of each stage the last KEPT_LOGS stay.
KEPT_LOGS = 10
PROGRESS_INTERVAL_SECONDS = 10.0
LOG_SUFFIX = ".log"


class JobLogFile:
    def __init__(self, path: Path, clock: Callable[[], float]) -> None:
        self.path = path
        self._clock = clock
        self._last_progress: dict[str, float] = {}
        self._is_broken = False

    @classmethod
    def create(cls, folder: Path, stage: str, now: datetime, clock: Callable[[], float]) -> JobLogFile | None:
        """A new log for a run of `stage`; the oldest ones beyond KEPT_LOGS are deleted. Two runs of a stage that start
        in the same second (the parts of a work) get a number each, never the same file. None if the folder cannot be
        written (it is logged)."""
        name = f"{stage}-{now:%Y%m%d-%H%M%S}"
        path = folder / f"{name}{LOG_SUFFIX}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for number in itertools.count(2):
                try:
                    with path.open("x", encoding="utf-8"):
                        break
                except FileExistsError:
                    path = folder / f"{name}-{number}{LOG_SUFFIX}"
            for old in sorted(folder.glob(f"{stage}-*{LOG_SUFFIX}"))[:-KEPT_LOGS]:
                old.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Could not create the job log %s: %s", path, error)
            return None
        return cls(path, clock)

    def write(self, text: str) -> None:
        if self._is_broken or not text:
            return
        try:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(text if text.endswith("\n") else text + "\n")
        except OSError as error:
            self._is_broken = True
            logger.warning("Could not write the job log %s: %s", self.path, error)

    def stamped(self, text: str) -> None:
        self.write(f"{datetime.now():%H:%M:%S} {text}")

    def started(self, label: str, arguments: list[str]) -> None:
        self.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {label}: {' '.join(arguments)}")

    def event(self, event: dict) -> None:
        """A protocol event as a line. Progress is written at most every PROGRESS_INTERVAL_SECONDS per step (and when it
        reaches its total): at 5 per second it would bury everything else."""
        if event["event"] == "progress":
            step, now = event["step"], self._clock()
            is_final = event.get("total") is not None and event["done"] >= event["total"]
            if not is_final and now - self._last_progress.get(step, float("-inf")) < PROGRESS_INTERVAL_SECONDS:
                return
            self._last_progress[step] = now
        self.stamped(describe_event(event))

    def finished(self, status: str, exit_code: int | None, error: ErrorInfo) -> None:
        text = f"{status}" + ("" if exit_code is None else f" (exit code {exit_code})")
        self.stamped(f"Job {text}" + (f": {error}" if error else ""))
