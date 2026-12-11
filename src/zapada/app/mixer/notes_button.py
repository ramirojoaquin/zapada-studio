"""Notes button of a row of the Tracks panel (TRN-06): it shows the notes of the track or, if it has none yet,
transcribes them.

Its states come from the part (`parts.Part`) and from the job queue (`StageSlots.transcriptions`):

- with notes: opens the part in its viewer;
- without notes and transcribable: "Transcribe" (the notes with a + sign), which queues the transcription;
- transcribing: a ring with the real progress of the job and the percentage in the tooltip;
- failed: the error icon, the reason in the tooltip and a click to try again;
- not possible (a silent track, the drums without their pieces): off with the reason.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.ui.display_format import format_percent
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call
from zapada.errors import NO_ERROR, ErrorInfo

NOTES_BUTTON_SIZE = 24
RING_WIDTH = 2.0
RING_MARGIN = 2.0
# Without measured progress yet (the job queued, or the running step does not report how far it is) the ring shows a
# fixed arc of this length, in degrees.
WAITING_ARC_DEGREES = 60
PLUS_SIZE = 7.0


class NotesStatus(Enum):
    HAS_NOTES = "has-notes"
    CAN_TRANSCRIBE = "can-transcribe"
    TRANSCRIBING = "transcribing"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class TrackTranscription:
    """The state of a track's notes button: `fraction` is the job progress (0 to 1, None if not measured) and `error`
    the reason of a job that failed or of why it cannot be transcribed."""

    status: NotesStatus
    fraction: float | None = None
    error: ErrorInfo = NO_ERROR


class TrackNotesButton(IconButton):
    """The notes button of a row. It emits `notes_requested` with notes and `transcribe_requested` without them (also to
    retry or, while transcribing, so the view says where to follow it)."""

    notes_requested = Signal()
    transcribe_requested = Signal()

    def __init__(self, has_notes: bool, parent: QWidget | None = None) -> None:
        super().__init__("ph.music-notes", size=NOTES_BUTTON_SIZE, parent=parent)
        self.setObjectName("TrackNotesButton")
        self.state = TrackTranscription(NotesStatus.HAS_NOTES if has_notes else NotesStatus.BLOCKED)
        self.clicked.connect(self._on_clicked)
        bind_call(self, self._refresh)

    def set_state(self, state: TrackTranscription) -> None:
        if state == self.state:
            return
        self.state = state
        self._refresh()

    def _refresh(self) -> None:
        status = self.state.status
        self.setEnabled(status != NotesStatus.BLOCKED)
        if status == NotesStatus.FAILED:
            self.setIcon(icon("ph.warning-circle", theme.DANGER, theme.DANGER, theme.DANGER))
        elif status == NotesStatus.TRANSCRIBING:
            self.setIcon(icon("ph.music-notes", theme.ACCENT_TEXT, theme.ACCENT_TEXT, theme.ACCENT_TEXT))
        else:
            self.setIcon(icon("ph.music-notes"))
        self.setToolTip(self._tooltip())
        self.update()

    def _tooltip(self) -> str:
        state = self.state
        if state.status == NotesStatus.HAS_NOTES:
            return self.tr("Show the notes of this track")
        if state.status == NotesStatus.CAN_TRANSCRIBE:
            return self.tr(
                "Transcribe this track: its notes appear here when the job ends (follow it in the Jobs panel)")
        if state.status == NotesStatus.TRANSCRIBING:
            if state.fraction is None:
                return self.tr("Transcribing: waiting for its turn in the Jobs panel")
            return self.tr("Transcribing: {percent}").format(percent=format_percent(state.fraction))
        if state.status == NotesStatus.FAILED:
            return self.tr("The transcription failed: {error}\nClick to try again.").format(
                error=error_text(state.error))
        if state.error.code:
            return self.tr("Cannot transcribe it: {error}").format(error=error_text(state.error))
        return self.tr("No notes yet: this track has not been transcribed")

    def _on_clicked(self) -> None:
        if self.state.status == NotesStatus.HAS_NOTES:
            self.notes_requested.emit()
        else:
            self.transcribe_requested.emit()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        status = self.state.status
        if status not in (NotesStatus.TRANSCRIBING, NotesStatus.CAN_TRANSCRIBE):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if status == NotesStatus.CAN_TRANSCRIBE:
            self._paint_plus(painter)
        else:
            self._paint_ring(painter)
        painter.end()

    def _paint_ring(self, painter: QPainter) -> None:
        """Progress ring around the icon: the empty track faint and what is done in accent, from the top and clockwise.
        """
        inset = RING_MARGIN + RING_WIDTH / 2
        ring = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        painter.setPen(QPen(theme.BORDER_STRONG, RING_WIDTH))
        painter.drawEllipse(ring)
        fraction = self.state.fraction
        degrees = WAITING_ARC_DEGREES if fraction is None else max(0.0, min(1.0, fraction)) * 360
        pen = QPen(theme.ACCENT, RING_WIDTH)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(ring, 90 * 16, -round(degrees * 16))

    def _paint_plus(self, painter: QPainter) -> None:
        """A small + at the bottom right: the track has no notes yet and the click asks for them."""
        center = QPointF(self.width() - PLUS_SIZE / 2 - 1, self.height() - PLUS_SIZE / 2 - 1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.ACCENT)
        painter.drawEllipse(center, PLUS_SIZE / 2 + 1, PLUS_SIZE / 2 + 1)
        pen = QPen(theme.BACKGROUND, 1.4)
        painter.setPen(pen)
        half = PLUS_SIZE / 2 - 1.5
        painter.drawLine(QPointF(center.x() - half, center.y()), QPointF(center.x() + half, center.y()))
        painter.drawLine(QPointF(center.x(), center.y() - half), QPointF(center.x(), center.y() + half))
