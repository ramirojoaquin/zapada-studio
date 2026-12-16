"""The notation of one part inside its own viewer (the drums and the percussion): the work's score in Strip, with only
that part's staves and the cursor of the time, drawn by the score viewer itself (`ScoreView`). The score is the one of
the Staff viewer: the draft written from the notes with the work's beats and downbeats (note values, rests, beams,
bars and time signature; a drum set staff for a kit and a 1-line staff per instrument for the rest of the percussion),
or the imported one. Without a score it offers to create it, as the Staff viewer does."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from zapada.app.viewers.score.score_engraving import LAYOUT_STRIP
from zapada.app.viewers.score.score_loading import PartRow, ScoreSources
from zapada.app.viewers.score.score_view import ScoreView
from zapada.audio.playback_clock import PlaybackClock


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

    def _show_part(self) -> None:
        self.score.set_part(part_row_index(self.score.part_rows, self.track))

    def update_playhead(self) -> None:
        self.score.update_playhead()

    def set_marks(self, marker_times: list[float], loop: tuple[float, float] | None) -> None:
        self.score.set_marks(marker_times, loop)
