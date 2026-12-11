"""Synchronization of a score with the recording (COMP-15): a table of anchors (bar, audio second).

Each anchor says at which second of the recording a bar of the score starts. Between two anchors time runs linearly
in quarter notes, and outside them it follows the slope of the nearest stretch, so the cursor interpolates. The
table is built on its own with the detected beats (`<source>.tempo.json` or the downbeats of `markers.json`), is
corrected with taps while it plays or by dragging an anchor, and keeps its history for undo and redo.
File format in docs/formats.md ("score/<source>.sync.json").
"""
from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.score.score_timing import QuarterClock, TempoGrid

SYNC_VERSION = 1
ORIGIN_AUTO = "auto"
ORIGIN_MANUAL = "manual"
MIN_GAP_SECONDS = 0.05  # minimum separation between neighboring anchors: the clock has to keep growing
HISTORY_LIMIT = 200


class ScoreSyncError(CodedError):
    """The score's sync table could not be read or saved."""


@dataclass(frozen=True)
class SyncAnchor:
    """Bar `measure` (index from 0 in the order of Verovio's time map) starts at `seconds`."""

    measure: int
    seconds: float
    origin: str = ORIGIN_MANUAL


@dataclass(frozen=True)
class SyncFile:
    measure_count: int
    anchors: tuple[SyncAnchor, ...]


def read_sync_file(path: Path) -> SyncFile:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if document["version"] != SYNC_VERSION:
            raise ValueError(f"unsupported version {document['version']}")
        anchors = tuple(SyncAnchor(int(entry["measure"]), float(entry["seconds"]), str(entry["origin"]))
                        for entry in document["anchors"])
        return SyncFile(int(document["measure_count"]), anchors)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ScoreSyncError("score-sync-unreadable", str(error), path=str(path)) from error


def write_sync_file(path: Path, measure_count: int, anchors: Iterable[SyncAnchor]) -> None:
    """Writes to a neighboring temporary file and moves it to the final name: a half-written one is never left."""
    document = {"version": SYNC_VERSION, "measure_count": measure_count,
                "anchors": [{"measure": anchor.measure, "seconds": round(anchor.seconds, 4), "origin": anchor.origin}
                            for anchor in anchors]}
    try:
        write_json_atomically(Path(path), document, indent=1)
    except OSError as error:
        raise ScoreSyncError("score-sync-unsaveable", str(error), path=str(path)) from error


def arm_from_grid(measure_count: int, grid: TempoGrid) -> tuple[SyncAnchor, ...]:
    """One anchor per bar from the score's tempo map; empty if it counts other bars than the score."""
    if len(grid.measures) != measure_count:
        return ()
    return tuple(SyncAnchor(index, grid.beats[start_beat], ORIGIN_AUTO)
                 for index, (start_beat, _beats) in enumerate(grid.measures))


def arm_from_downbeats(measure_count: int, downbeats: Sequence[float]) -> tuple[SyncAnchor, ...]:
    """One anchor per detected downbeat, taking the first as bar 1; the bars left without a downbeat follow the slope of
    the last stretch. Downbeats too close together (less than MIN_GAP_SECONDS) are discarded."""
    anchors: list[SyncAnchor] = []
    for index, seconds in enumerate(downbeats[:measure_count]):
        if not anchors or seconds >= anchors[-1].seconds + MIN_GAP_SECONDS:
            anchors.append(SyncAnchor(index, float(seconds), ORIGIN_AUTO))
    return tuple(anchors)


def sync_clock(anchors: Sequence[SyncAnchor], measure_quarters: Sequence[float]) -> QuarterClock | None:
    """Clock (quarter note, second) from the anchors; None with fewer than 2 valid anchors, meaning the usual tempo
    still applies. An anchor of a bar the score does not have is ignored."""
    points: list[tuple[float, float]] = []
    for anchor in sorted(anchors, key=lambda entry: entry.measure):
        if not 0 <= anchor.measure < len(measure_quarters):
            continue
        point = (float(measure_quarters[anchor.measure]), anchor.seconds)
        if not points or (point[0] > points[-1][0] and point[1] > points[-1][1]):
            points.append(point)
    if len(points) < 2:
        return None
    return QuarterClock([quarter for quarter, _seconds in points], [seconds for _quarter, seconds in points])


def measure_position(clock: QuarterClock, measure_quarters: Sequence[float], seconds: float) -> float:
    """Where an audio second falls in the score, in bars: 3.5 is the middle of the bar with index 3."""
    quarter = clock.quarter_at(seconds)
    index = min(max(bisect_right(measure_quarters, quarter) - 1, 0), len(measure_quarters) - 1)
    if index + 1 < len(measure_quarters):
        length = measure_quarters[index + 1] - measure_quarters[index]
    else:
        length = measure_quarters[index] - measure_quarters[index - 1] if index else 1.0
    return index + (quarter - measure_quarters[index]) / length


def drag_seconds(anchor_seconds: float, delta_x: float, measure_width: float, measure_seconds: float,
                 lower: float, upper: float) -> float:
    """The second that dragging an anchor `delta_x` on the score leads to: the bar occupies `measure_width` and lasts
    `measure_seconds`, so each horizontal unit is worth `measure_seconds / measure_width`. The result does not cross the
    neighboring anchors (`lower` and `upper`, at MIN_GAP_SECONDS from them)."""
    rate = measure_seconds / measure_width if measure_width > 0 else 0.0
    return min(max(anchor_seconds + delta_x * rate, lower + MIN_GAP_SECONDS), upper - MIN_GAP_SECONDS)


class SyncTable:
    """The anchors of a score of `measure_count` bars, with undo and redo. Each change returns whether it did anything;
    those that change nothing do not enter the history."""

    def __init__(self, measure_count: int, anchors: Iterable[SyncAnchor] = ()) -> None:
        self.measure_count = measure_count
        self._anchors: dict[int, SyncAnchor] = {anchor.measure: anchor for anchor in anchors
                                                if 0 <= anchor.measure < measure_count}
        self._undo: list[tuple[SyncAnchor, ...]] = []
        self._redo: list[tuple[SyncAnchor, ...]] = []
        self._last_tapped = -1

    @property
    def anchors(self) -> tuple[SyncAnchor, ...]:
        return tuple(self._anchors[measure] for measure in sorted(self._anchors))

    def anchor_at(self, measure: int) -> SyncAnchor | None:
        return self._anchors.get(measure)

    def next_measure_to_tap(self) -> int:
        """The bar that follows the last one tapped; the first if none has been tapped yet."""
        return min(self._last_tapped + 1, self.measure_count - 1)

    def tap(self, measure: int, seconds: float) -> bool:
        """A tap: the bar starts now. The anchors that would be out of order with this one (those of later bars that
        already passed, those of earlier ones that have not arrived yet) are removed: the tap rules."""
        if not 0 <= measure < self.measure_count or seconds < 0:
            return False
        kept = {index: anchor for index, anchor in self._anchors.items()
                if (index < measure and anchor.seconds <= seconds - MIN_GAP_SECONDS)
                or (index > measure and anchor.seconds >= seconds + MIN_GAP_SECONDS)}
        kept[measure] = SyncAnchor(measure, seconds, ORIGIN_MANUAL)
        self._last_tapped = measure
        return self._commit(kept)

    def move(self, measure: int, seconds: float) -> bool:
        """Drags an anchor to another second. It does not cross its neighbors: it stays MIN_GAP_SECONDS from them."""
        anchor = self._anchors.get(measure)
        if anchor is None:
            return False
        lower, upper = self.neighbor_limits(measure)
        seconds = min(max(seconds, lower + MIN_GAP_SECONDS), upper - MIN_GAP_SECONDS)
        if seconds == anchor.seconds and anchor.origin == ORIGIN_MANUAL:
            return False
        moved = dict(self._anchors)
        moved[measure] = SyncAnchor(measure, seconds, ORIGIN_MANUAL)
        return self._commit(moved)

    def neighbor_limits(self, measure: int) -> tuple[float, float]:
        """The seconds of the neighboring anchors (minus and plus infinity if there are none)."""
        before = [anchor.seconds for index, anchor in self._anchors.items() if index < measure]
        after = [anchor.seconds for index, anchor in self._anchors.items() if index > measure]
        return (max(before) if before else float("-inf")), (min(after) if after else float("inf"))

    def remove(self, measure: int) -> bool:
        if measure not in self._anchors:
            return False
        return self._commit({index: anchor for index, anchor in self._anchors.items() if index != measure})

    def replace_all(self, anchors: Iterable[SyncAnchor]) -> bool:
        """Replaces the whole table (building it from the beats or emptying it) as a single step of the history."""
        return self._commit({anchor.measure: anchor for anchor in anchors if 0 <= anchor.measure < self.measure_count})

    def _commit(self, anchors: dict[int, SyncAnchor]) -> bool:
        if anchors == self._anchors:
            return False
        self._undo.append(self.anchors)
        del self._undo[:-HISTORY_LIMIT]
        self._redo.clear()
        self._anchors = anchors
        return True

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self.anchors)
        self._anchors = {anchor.measure: anchor for anchor in self._undo.pop()}
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self.anchors)
        self._anchors = {anchor.measure: anchor for anchor in self._redo.pop()}
        return True
