"""The body of the voice viewer (VIS-17): the roll with its keyboard and, beside it, the karaoke of `karaoke.py` (the
same component as the Karaoke viewer, with the app settings). By mode one, the other or both show with an adjustable
splitter; the share of both together is `VOICE_BOTH_WEIGHTS` (the same the video uses)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter, QWidget

from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS, VoiceWidget
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.view_state import VOICE_MODES

VOICE_ROLL, VOICE_KARAOKE, VOICE_BOTH = VOICE_MODES
SPLITTER_REFERENCE_WIDTH = 1000


class VoicePanel(QSplitter):
    """Voice roll (left) and karaoke (right); `set_mode` shows the roll, the karaoke or both."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(6)
        self.voice = VoiceWidget(clock)
        self.karaoke = KaraokeWidget(clock)
        self.addWidget(self.voice)
        self.addWidget(self.karaoke)
        self.mode = VOICE_ROLL
        self.set_mode(VOICE_BOTH)

    def set_mode(self, mode: str) -> None:
        """Roll, karaoke or both. Going back to both restores the usual share."""
        if mode == self.mode:
            return
        self.mode = mode
        self.voice.setVisible(mode != VOICE_KARAOKE)
        self.karaoke.setVisible(mode != VOICE_ROLL)
        if mode == VOICE_BOTH:
            self.setSizes([round(SPLITTER_REFERENCE_WIDTH * weight / sum(VOICE_BOTH_WEIGHTS))
                           for weight in VOICE_BOTH_WEIGHTS])
