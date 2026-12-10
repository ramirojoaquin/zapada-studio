"""El cuerpo del visor de voz (VIS-17): el rollo con su teclado y, al costado, el karaoke de `karaoke.py` (el mismo
componente que el visor Karaoke, con los ajustes de la app). Según el modo se ve uno, el otro o los dos con un
divisor ajustable; la proporción de los dos juntos es `VOICE_BOTH_WEIGHTS` (la misma que usa el video)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter, QWidget

from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS, VoiceWidget
from zapada.audio.playback_clock import PlaybackClock

SPLITTER_REFERENCE_WIDTH = 1000


class VoicePanel(QSplitter):
    """Rollo (izquierda) y karaoke (derecha) de la voz; `set_mode` muestra el rollo, el karaoke o los dos."""

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(6)
        self.voice = VoiceWidget(clock)
        self.karaoke = KaraokeWidget(clock)
        self.addWidget(self.voice)
        self.addWidget(self.karaoke)
        self.mode = "roll"
        self.set_mode("both")

    def set_mode(self, mode: str) -> None:
        """Rollo, karaoke o los dos. Al pasar a los dos vuelve la proporción de siempre."""
        if mode == self.mode:
            return
        self.mode = mode
        self.voice.setVisible(mode != "karaoke")
        self.karaoke.setVisible(mode != "roll")
        if mode == "both":
            self.setSizes([round(SPLITTER_REFERENCE_WIDTH * weight / sum(VOICE_BOTH_WEIGHTS))
                           for weight in VOICE_BOTH_WEIGHTS])
