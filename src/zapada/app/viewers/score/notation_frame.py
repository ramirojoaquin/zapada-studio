"""The Score of the drums and the percussion offscreen (input of the video export): the part's notation drawn frame by
frame, given a time and without a window, as the viewer shows it (`PartNotation`: the work's score in Strip with only
the part's staves, their names and the cursor).

It is a `PartNotation` of its own, never shown on screen (`WA_DontShowOnScreen`), with its own clock: each frame jumps
the clock to the asked time, the strip follows the cursor as on screen, and it is painted with `QWidget.render` on the
frame's `QPainter`. The score is engraved once, in the drawing process itself, and drawn at the zoom that fills the
frame's height with the whole strip (nobody can scroll or zoom a video), without scroll bars.
"""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.viewers.score.part_notation import PartNames, PartNotation
from zapada.app.viewers.score.score_loading import ScoreSources
from zapada.audio.playback_clock import PlaybackClock


class OffscreenNotation:
    """`ViewerFrame` of the Score of a part. Build it with `load`, which says whether the score could be engraved."""

    def __init__(self, sources: ScoreSources, track: str, names: PartNames) -> None:
        self.clock = PlaybackClock()
        self.notation = PartNotation(self.clock)
        self.notation.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.notation.score.has_scroll_bars = False
        self.notation.score.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.notation.set_sources(sources, can_generate=False)
        self.notation.set_track(track)
        self.notation.set_part_names(names)
        self._size = (0, 0)

    def load(self) -> bool:
        """Engraves the part's staves; False when the score has none to show (it could not be engraved)."""
        is_ready = self.notation.score.load_now()
        self.notation.show()
        return is_ready

    def paint_frame(self, painter: QPainter, rect: QRectF, seconds: float) -> None:
        size = (max(1, round(rect.width())), max(1, round(rect.height())))
        if size != self._size:
            self._size = size
            self.notation.resize(*size)
            # The layouts of the view are redone with events the window would handle before painting.
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            self.notation.score.fit_height()
        self.clock.jump(seconds)
        self.notation.update_playhead()
        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, theme.BACKGROUND)
        self.notation.render(painter, QPoint(round(rect.left()), round(rect.top())),
                             renderFlags=QWidget.RenderFlag.DrawChildren)
        painter.restore()
