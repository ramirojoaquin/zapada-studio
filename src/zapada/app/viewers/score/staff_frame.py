"""El pentagrama fuera de pantalla (VIS-18, entrada de F10): la vista Notes (el acorde anotado sobre el pentagrama
fijo) dibujada cuadro por cuadro, dado un tiempo y sin ventana.

Es una `NotesView` propia, que nunca se muestra en pantalla (`WA_DontShowOnScreen`), con las mismas notas, pedal,
tonalidad y transposición que el visor; cada cuadro la lleva al tiempo pedido y la pinta con `QWidget.render` sobre el
`QPainter` del cuadro. No toca el visor de la ventana ni su reloj. Pages y Strip (la partitura entera de Verovio) no
tienen todavía versión fuera de pantalla.
"""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.viewers.piano.keyboard import HandNoteIndex
from zapada.app.viewers.score.notes_view import NotesView
from zapada.score.harmony import Key


class OffscreenStaff:
    """`ViewerFrame` del pentagrama fijo."""

    def __init__(self) -> None:
        self.view = NotesView()
        self.view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.view.show()

    def set_source(self, index: HandNoteIndex | None, is_transcribed: bool, pedal: Sequence[dict] | None = None) -> None:
        self.view.set_source(index, is_transcribed, pedal)

    def set_key(self, key: Key | None) -> None:
        self.view.set_key(key)

    def set_transpose(self, semitones: int) -> None:
        self.view.set_transpose(semitones)

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        width, height = max(1, round(rect.width())), max(1, round(rect.height()))
        if self.view.size().width() != width or self.view.size().height() != height:
            self.view.resize(width, height)
        self.view.update_time(seconds)
        # Un acorde que aparece o se va muestra u oculta etiquetas, y sus diseños se rehacen con eventos que la
        # ventana atendería antes de pintar: acá se atienden ya, para que el cuadro no dependa del anterior.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, theme.BACKGROUND)
        self.view.render(painter, QPoint(round(rect.left()), round(rect.top())), renderFlags=QWidget.RenderFlag.DrawChildren)
        painter.restore()
