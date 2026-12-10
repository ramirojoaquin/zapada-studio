"""Short listen of a work's recording ("Listen 10 s" when the mode detection hesitates) with an mpv of its own, without
video, that does not touch the work's player.

Output: the system one in normal use; none (`ao=null`) with the offscreen platform or with ZAPADA_AUDIO_DEVICE=null,
so the tests never sound on the sound card.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import mpv
from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.mpv_video import create_mpv_with, is_headless
from zapada.audio.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE

logger = logging.getLogger(__name__)

PREVIEW_SECONDS = 10.0


def centered_start(duration: float, length: float = PREVIEW_SECONDS) -> float:
    """Where the listen starts: the stretch of `length` seconds at the center of the piece (from the start if the piece
    is shorter or its length is unknown)."""
    return max(0.0, (duration - length) / 2)


def is_null_output() -> bool:
    return is_headless() or os.environ.get(AUDIO_DEVICE_ENV, "") == NULL_AUDIO_DEVICE


class AudioPreview(QObject):
    """`playing_changed` reports when it starts and when it ends (on its own after PREVIEW_SECONDS or with `stop`);
    `failed` carries the detail if mpv could not start."""

    playing_changed = Signal(bool)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.player: mpv.MPV | None = None
        self._end_timer = QTimer(self)
        self._end_timer.setSingleShot(True)
        self._end_timer.setInterval(round(PREVIEW_SECONDS * 1000))
        self._end_timer.timeout.connect(self.stop)

    @property
    def is_playing(self) -> bool:
        return self.player is not None

    def play(self, audio_file: Path, duration: float) -> None:
        """Plays PREVIEW_SECONDS from the center of `audio_file`; if it was already sounding, starts again."""
        self.stop()
        options = {"config": False, "video": False, "idle": True, "start": f"{centered_start(duration):.3f}",
                   "length": f"{PREVIEW_SECONDS:.3f}"}
        if is_null_output():
            options["ao"] = "null"
        try:
            player = create_mpv_with(options)
            player.play(str(audio_file))
        except (OSError, SystemError, mpv.ShutdownError) as error:
            logger.error("Could not play the preview of %s: %s", audio_file, error)
            self.failed.emit(str(error))
            return
        self.player = player
        self._end_timer.start()
        self.playing_changed.emit(True)

    def stop(self) -> None:
        self._end_timer.stop()
        if self.player is None:
            return
        player, self.player = self.player, None
        player.terminate()
        self.playing_changed.emit(False)
