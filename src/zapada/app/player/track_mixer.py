"""The track mixer inside the app: it starts the mixer process (zapada.audio.mix_host) once per run and passes it
the commands; its replies arrive as Qt signals in the UI thread. What sounds and when lives in PlayerController;
this is only the link with the process."""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from zapada.app.player.host_process import HostLink, HostProcess, start_host_process
from zapada.audio.mix_host import run_mix_process

logger = logging.getLogger(__name__)


def start_mix_process() -> HostLink:
    return start_host_process(run_mix_process, "mixer")


class TrackMixer(QObject):
    """Link with the mixer process. Tests replace `host_starter` (a thread with a null output)."""

    loaded = Signal(float)
    failed = Signal(object)
    position_reported = Signal(float, float, dict, tuple)
    ended = Signal()
    counted_in = Signal()
    _replied = Signal(object)

    def __init__(self, parent: QObject | None = None, host_starter: Callable[[], HostLink] = start_mix_process) -> None:
        super().__init__(parent)
        self._host = HostProcess("mixer", host_starter, self._replied.emit)
        self.is_closed = False
        # Jumps sent to the current process: a position it reports having received fewer is from before the last
        # jump (it was still in the Pipe) and would pull the clock and the video back to where playback no longer is.
        self._seeks_sent = 0
        self._replied.connect(self._on_reply)

    def _on_reply(self, reply: tuple) -> None:
        name, *arguments = reply
        if name == "position":
            *position, seeks_received = arguments
            if seeks_received == self._seeks_sent:
                self.position_reported.emit(*position)
        elif name == "loaded":
            self.loaded.emit(arguments[0])
        elif name == "failed":
            self.failed.emit(arguments[0])
        elif name == "counted_in":
            self.counted_in.emit()
        elif name == "opened":
            latency, scheduling = arguments
            logger.info("Mix output open: latency %.1f ms, %s", latency * 1000, scheduling)
        elif name == "closed":
            blocks, underflows, max_busy = arguments
            logger.info("Mix output closed: %d blocks, %d buffer underflows, slowest callback %.1f ms",
                        blocks, underflows, max_busy * 1000)
        elif name == "ended" and not self.is_closed:
            logger.error("The mixer process ended on its own")
            self._host.forget()
            self.ended.emit()

    def send(self, *command) -> None:
        """Sends a command (see zapada.audio.mix_host); starts the process the first time, or again after it died."""
        if self.is_closed:
            return
        if not self._host.is_running:
            self._host.start()
            self._seeks_sent = 0
        if command[0] == "seek":
            self._seeks_sent += 1
        self._host.send(command)

    def shutdown(self) -> None:
        self.is_closed = True
        self._host.shutdown()
