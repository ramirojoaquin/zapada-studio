"""The notation of one part inside its own viewer (the drums and the percussion): the work's score in Strip, with only
that part's staves and the cursor of the time, drawn by the score viewer itself (`ScoreView`). The score is the one of
the Staff viewer: the draft written from the notes with the work's beats and downbeats (note values, rests, beams,
bars and time signature; a drum set staff for a kit and a 1-line staff per instrument for the rest of the percussion),
or the imported one. Without a score it offers to create it, as the Staff viewer does. Each staff carries its name at
the left, in the person's language: the part's on a drum set staff or a single staff, and on a 1-line staff that of
its instrument, the name of its track when the set is split into tracks, as the percussion viewer names its rows."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from zapada.app.ui.data_names import percussion_lane_name
from zapada.app.viewers.score.score_engraving import LAYOUT_STRIP
from zapada.app.viewers.score.score_loading import PartRow, ScoreSources
from zapada.app.viewers.score.score_view import ScoreView
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.percussion_sounds import PercussionLane
from zapada.score.percussion_notation import KIT_STAFF, lane_by_id

# The name of the part and the names of the lanes whose instrument has a track of its own, in the current language.
PartNames = Callable[[], tuple[str, dict[str, str]]]


def part_row_index(rows: list[PartRow], track: str | None) -> int | None:
    """The row of parts.json written from `track`, or from the closest track above it (a percussion instrument is
    written inside its set); None if the score has none, and it shows whole."""
    if not track:
        return None
    candidates = [track]
    while "/" in candidates[-1]:
        candidates.append(candidates[-1].rsplit("/", 1)[0])
    for candidate in candidates:
        index = next((position for position, row in enumerate(rows) if row.track == candidate), None)
        if index is not None:
            return index
    return None


def staff_names(row: PartRow | None, part_name: str, lane_names: dict[str, str]) -> tuple[str, ...]:
    """The name of each staff of the row: the part's on the drum set staff, a lane's track or instrument on a 1-line
    staff; a score that does not say which instrument each staff holds names only a part with a single staff."""
    if row is None:
        return ()
    if not row.lanes:
        return (part_name,) if len(row.parts) == 1 else ()
    return tuple(part_name if lane_id == KIT_STAFF else lane_names.get(lane_id) or lane_name(lane_id, part_name)
                 for lane_id in row.lanes)


def lane_name(lane_id: str, fallback: str) -> str:
    """The name of a percussion instrument by its lane id ("Percussion 2" for an unnamed one); `fallback` for a lane
    this version of the app does not know."""
    return percussion_lane_name(lane_by_id(lane_id) or PercussionLane(lane_id, fallback))


class PartNotation(QWidget):
    """The score of the work in Strip, showing the staves of one part. Clicking it seeks, as in the Staff viewer; its
    bar controls are not shown (zoom with Ctrl and the wheel)."""

    seek_requested = Signal(float)
    generate_requested = Signal()

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PartNotation")
        self.track: str | None = None
        self.score = ScoreView(clock)
        self.score.set_layout(LAYOUT_STRIP)
        # The controls the Staff viewer puts in its bar stay inside a hidden holder: never a window of their own.
        self._controls_holder = QWidget(self)
        self._controls_holder.hide()
        for _zone, control in self.score.bar_controls:
            control.setParent(self._controls_holder)
        self._part_names: PartNames | None = None
        self.score.set_staff_namer(self._name_staves)
        self.score.seek_requested.connect(self.seek_requested)
        self.score.generate_requested.connect(self.generate_requested)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.score)

    @property
    def sources(self) -> ScoreSources | None:
        return self.score.sources

    def set_sources(self, sources: ScoreSources | None, can_generate: bool = True) -> None:
        """The score files of the open work (None without a score)."""
        self.score.set_sources(sources, can_generate)
        self._show_part()

    def set_track(self, track: str | None) -> None:
        """The track of the part the viewer shows: only its staves are drawn."""
        self.track = track
        self._show_part()

    def set_part_names(self, names: PartNames | None) -> None:
        """Where the staff names come from (`PartNames`); None writes no names."""
        self._part_names = names
        self.score.refresh_staff_names()

    def _name_staves(self, row: PartRow | None) -> tuple[str, ...]:
        if self._part_names is None:
            return ()
        part_name, lane_names = self._part_names()
        return staff_names(row, part_name, lane_names)

    def _show_part(self) -> None:
        self.score.set_part(part_row_index(self.score.part_rows, self.track))

    def update_playhead(self) -> None:
        self.score.update_playhead()

    def set_marks(self, marker_times: list[float], loop: tuple[float, float] | None) -> None:
        self.score.set_marks(marker_times, loop)
