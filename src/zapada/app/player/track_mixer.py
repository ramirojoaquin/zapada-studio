"""The track mixer inside the app: it starts the mixer process (zapada.audio.mix_host) once per run and passes it
the commands; its replies arrive as Qt signals in the UI thread. What sounds and when lives in PlayerController;
this is only the link with the process."""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from zapada.app.player.host_process import HostLink, HostProcess, start_host_process
from zapada.audio.mix_host import run_mix_process
from zapada.audio.output_devices import DEFAULT_SAMPLE_RATE, OutputSettings

logger = logging.getLogger(__name__)


def start_mix_process() -> HostLink:
    return start_host_process(run_mix_process, "mixer")


class TrackMixer(QObject):
    """Link with the mixer process. Tests replace `host_starter` (a thread with a null output).

    The output's driver, device and buffer (`output_settings`) go first to every process it starts; `apply_output`
    changes them live and answers with `output_changed` (latency in seconds, block in frames) or `output_failed` (the
    error and the settings that stayed). `underflowed` carries the new underflows of the output while it sounds."""

    loaded = Signal(float)
    failed = Signal(object)
    position_reported = Signal(float, float, dict, tuple)
    ended = Signal()
    counted_in = Signal()
    output_changed = Signal(float, int)
    output_failed = Signal(object, object)
    underflowed = Signal(int)
    _replied = Signal(object)

    def __init__(self, parent: QObject | None = None, host_starter: Callable[[], HostLink] = start_mix_process) -> None:
        super().__init__(parent)
        self._host = HostProcess("mixer", host_starter, self._replied.emit)
        self.is_closed = False
        # Jumps sent to the current process: a position it reports having received fewer is from before the last
        # jump (it was still in the Pipe) and would pull the clock and the video back to where playback no longer is.
        self._seeks_sent = 0
        self.output_settings = OutputSettings()
        # Sample rate of the loaded work (the buffer's milliseconds in Settings are shown at it).
        self.sample_rate = DEFAULT_SAMPLE_RATE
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
        elif name == "underflows":
            self.underflowed.emit(arguments[0])
        elif name == "output":
            latency, block_frames, scheduling = arguments
            logger.info("Mix output set to %s: latency %.1f ms, %s", self.output_settings, latency * 1000,
                        scheduling or "closed")
            self.output_changed.emit(latency, block_frames)
        elif name == "output_failed":
            info, previous = arguments
            self.output_settings = OutputSettings(*previous)
            logger.warning("The mix output did not open: %s; it stays at %s", info, self.output_settings)
            self.output_failed.emit(info, self.output_settings)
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

    def set_output(self, settings: OutputSettings) -> None:
        """The saved output, for the next process this link starts (it does not start one)."""
        self.output_settings = settings

    def apply_output(self, settings: OutputSettings) -> None:
        """Changes the output now (starting the process if needed, so the device is tried); the answer comes as
        `output_changed` or `output_failed`."""
        self.output_settings = settings
        self.send(*settings.as_order())

    def send(self, *command) -> None:
        """Sends a command (see zapada.audio.mix_host); starts the process the first time, or again after it died, and
        gives it the output settings first."""
        if self.is_closed:
            return
        if not self._host.is_running:
            self._host.start()
            self._seeks_sent = 0
            if command[0] != "output":
                self._host.send(self.output_settings.as_order())
        if command[0] == "load":
            self.sample_rate = int(command[2])
        if command[0] == "seek":
            self._seeks_sent += 1
        self._host.send(command)

    def shutdown(self) -> None:
        self.is_closed = True
        self._host.shutdown()
