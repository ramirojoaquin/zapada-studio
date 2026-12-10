"""Botón de notas de una fila del panel Pistas (TRN-06): muestra las notas de la pista o, si todavía no tiene, las
transcribe.

Sus estados salen de la parte (`parts.Part`) y de la cola de trabajos (`StageSlots.transcriptions`):

- con notas: abre la parte en su visor;
- sin notas y transcribible: "Transcribe" (las notas con un signo +), que encola la transcripción;
- transcribiendo: un anillo con el avance real del trabajo y el porcentaje en el tooltip;
- falló: el ícono de error, el motivo en el tooltip y un clic para probar de nuevo;
- no se puede (una pista silenciosa, la batería sin sus piezas): apagado con el motivo.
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
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call
from zapada.errors import NO_ERROR, ErrorInfo

NOTES_BUTTON_SIZE = 24
RING_WIDTH = 2.0
RING_MARGIN = 2.0
# Sin avance medido todavía (el trabajo en cola, o el paso que corre no informa cuánto lleva) el anillo muestra un arco
# fijo de este largo, en grados.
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
    """El estado del botón de notas de una pista: `fraction` es el avance del trabajo (0 a 1, None sin medir) y
    `error` el motivo de un trabajo que falló o de por qué no se puede transcribir."""

    status: NotesStatus
    fraction: float | None = None
    error: ErrorInfo = NO_ERROR


class TrackNotesButton(IconButton):
    """El botón de notas de una fila. Emite `notes_requested` con notas y `transcribe_requested` sin ellas (también
    para reintentar o, mientras transcribe, para que la vista diga dónde seguirlo)."""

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
            return self.tr("Transcribing: {percent} %").format(percent=round(state.fraction * 100))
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
        """Anillo de avance alrededor del ícono: la pista vacía tenue y lo hecho en acento, desde arriba y en el sentido
        de las agujas del reloj."""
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
        """Un + chico abajo a la derecha: la pista todavía no tiene notas y el clic las pide."""
        center = QPointF(self.width() - PLUS_SIZE / 2 - 1, self.height() - PLUS_SIZE / 2 - 1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.ACCENT)
        painter.drawEllipse(center, PLUS_SIZE / 2 + 1, PLUS_SIZE / 2 + 1)
        pen = QPen(theme.BACKGROUND, 1.4)
        painter.setPen(pen)
        half = PLUS_SIZE / 2 - 1.5
        painter.drawLine(QPointF(center.x() - half, center.y()), QPointF(center.x() + half, center.y()))
        painter.drawLine(QPointF(center.x(), center.y() - half), QPointF(center.x(), center.y() + half))
