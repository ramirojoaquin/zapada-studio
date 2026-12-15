"""The body of the voice viewer: the roll with its keyboard and, beside it, the karaoke of `karaoke.py` (the
same component as the Karaoke viewer, with the app settings). By mode one, the other or both show with an adjustable
splitter; the share of both together is `VOICE_BOTH_WEIGHTS` (the same the video uses)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from zapada.app.ui.resize_handle import ThemedSplitter
from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS, VoiceWidget
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.view_state import VOICE_MODES

VOICE_ROLL, VOICE_KARAOKE, VOICE_BOTH = VOICE_MODES
SPLITTER_REFERENCE_WIDTH = 1000


class VoicePanel(ThemedSplitter):
    """Voice roll (left) and karaoke (right); `set_mode` shows the roll, the karaoke or both."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.voice = VoiceWidget(clock)
        self.karaoke = KaraokeWidget(clock)
        self.addWidget(self.voice)
        self.addWidget(self.karaoke)
        self.mode = VOICE_ROLL
        self.chosen_roll_share: float | None = None
        self.splitterMoved.connect(self._remember_roll_share)
        self.set_mode(VOICE_BOTH)

    def set_mode(self, mode: str) -> None:
        """Roll, karaoke or both. Going back to both restores the usual share."""
        if mode == self.mode:
            return
        self.mode = mode
        self.voice.setVisible(mode != VOICE_KARAOKE)
        self.karaoke.setVisible(mode != VOICE_ROLL)
        if mode == VOICE_BOTH:
            self.set_roll_share(self.chosen_roll_share)

    def set_roll_share(self, share: float | None) -> None:
        """The share of the width the roll takes when both show (None: the usual one)."""
        self.chosen_roll_share = share
        roll = share if share is not None else VOICE_BOTH_WEIGHTS[0] / sum(VOICE_BOTH_WEIGHTS)
        if self.mode == VOICE_BOTH:
            self.reset_sizes((roll, 1.0 - roll), SPLITTER_REFERENCE_WIDTH)

    def _remember_roll_share(self, _position: int, _index: int) -> None:
        share = self.roll_share()
        if share is not None:
            self.chosen_roll_share = share

    def roll_share(self) -> float | None:
        """The share of the width the roll takes now, or None if only one of the two shows."""
        if self.mode != VOICE_BOTH:
            return None
        roll, karaoke = self.sizes()
        return roll / (roll + karaoke) if roll + karaoke > 0 else None
