"""The live piano inside the app: it starts the piano process (zapada.audio.live_piano_host) once per run, which
loads the SFZ without blocking the interface, and passes it the clock, the notes, the transposition, the loop, the
volume and when to open or close the audio output. Until it is ready (or if it fails) the app keeps the rendered
WAV."""
from __future__ import annotations

import logging
from collections.abc import Callable
from enum import Enum

from PySide6.QtCore import QObject, Signal

from zapada.app.player.host_process import HostLink, HostProcess, start_host_process
from zapada.audio.live_piano import PianoEvents
from zapada.audio.live_piano_host import run_piano_process
from zapada.audio.output_devices import OutputSettings
from zapada.audio.playback_clock import ClockState, PlaybackClock
from zapada.errors import ErrorInfo

logger = logging.getLogger(__name__)


def start_piano_process() -> HostLink:
    return start_host_process(run_piano_process, "live-piano")


class LivePianoState(Enum):
    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    FAILED = "failed"
    CLOSED = "closed"


class LivePiano(QObject):
    """State of the live piano for the interface. Tests replace `host_starter` (a thread with a fake synthesizer and
    output)."""

    ready = Signal()
    failed = Signal(object)
    _replied = Signal(object)

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None,
                 host_starter: Callable[[], HostLink] = start_piano_process) -> None:
        super().__init__(parent)
        self.clock = clock
        self.state = LivePianoState.IDLE
        self.error: ErrorInfo | None = None
        self.events: PianoEvents | None = None
        self.transpose = 0
        self.fine_semitones = 0.0
        self.loop: tuple[float, float] | None = None
        self.gain = 0.0
        self.is_active = False
        self.output_settings = OutputSettings()
        self._host = HostProcess("live-piano", host_starter, self._replied.emit)
        self._is_output_open = False
        self._replied.connect(self._on_reply)

    def is_ready(self) -> bool:
        return self.state == LivePianoState.READY

    def is_loading(self) -> bool:
        return self.state == LivePianoState.LOADING

    def start_loading(self) -> None:
        """Once per run. Commands sent while it loads wait in the Pipe."""
        if self.state != LivePianoState.IDLE:
            return
        self.state = LivePianoState.LOADING
        self._host.start()
        self.clock.listener = self._send_clock
        self._send_clock(self.clock.state(), self.clock.duration)
        self._send(self.output_settings.as_order())
        self._send(("events", self.events))
        self._send(("transpose", self.transpose))
        self._send(("tuning", self.fine_semitones))
        self._send(("loop", self.loop))
        self._send(("gain", self.gain))

    def _on_reply(self, reply: tuple) -> None:
        name, *arguments = reply
        if name == "ready":
            self._on_loaded(*arguments)
        elif name == "failed":
            self._is_output_open = False
            self.is_active = False
            self._fail(arguments[0])
        elif name == "opened":
            latency, scheduling = arguments
            logger.info("Live piano output open on %s: latency %.1f ms, %s", self.output_settings, latency * 1000,
                        scheduling)
        elif name == "closed":
            logger.info("Live piano output closed: %d blocks, %d buffer underflows", *arguments)
        elif name == "ended" and self.state in (LivePianoState.LOADING, LivePianoState.READY):
            self._fail(ErrorInfo("live-piano-process-ended"))

    def _on_loaded(self, seconds: float, resident_bytes: float) -> None:
        if self.state != LivePianoState.LOADING:
            return
        logger.info("Live piano ready in %.1f s (peak memory +%.0f MB)", seconds, resident_bytes / 1e6)
        self.state = LivePianoState.READY
        self.ready.emit()
        if self.is_active:
            self._open_output()

    def _fail(self, info: ErrorInfo) -> None:
        logger.error("Live piano not available: %s", info)
        self.state = LivePianoState.FAILED
        self.error = info
        self.failed.emit(info)

    def _send(self, command: tuple) -> None:
        if self.state in (LivePianoState.LOADING, LivePianoState.READY):
            self._host.send(command)

    def _send_clock(self, state: ClockState, duration: float) -> None:
        self._send(("clock", state, duration))

    def set_events(self, events: PianoEvents | None) -> None:
        if events is self.events:
            return
        self.events = events
        self._send(("events", events))

    def set_transpose(self, semitones: int) -> None:
        self.transpose = semitones
        self._send(("transpose", semitones))

    def set_fine_tuning(self, semitones: float) -> None:
        """The fine tuning (cents and reference A, in semitones): the host moves the A4 of the synthesizer."""
        self.fine_semitones = semitones
        self._send(("tuning", semitones))

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self.loop = loop
        self._send(("loop", loop))

    def set_gain(self, gain: float) -> None:
        self.gain = gain
        self._send(("gain", gain))

    def set_output(self, settings: OutputSettings) -> None:
        """The driver, device and buffer of Settings > Audio: an open output reopens on them."""
        if settings == self.output_settings:
            return
        self.output_settings = settings
        self._send(settings.as_order())

    def set_active(self, is_active: bool) -> None:
        """Opens the audio output while the piano has to sound and closes it when not."""
        if is_active == self.is_active:
            return
        self.is_active = is_active
        if not self.is_ready():
            return
        if is_active:
            self._open_output()
        else:
            self._close_output()

    def _open_output(self) -> None:
        self._is_output_open = True
        self._send(("open",))

    def _close_output(self) -> None:
        if self._is_output_open:
            self._is_output_open = False
            self._send(("close",))

    def shutdown(self) -> None:
        if self.clock.listener == self._send_clock:
            self.clock.listener = None
        self._close_output()
        self.state = LivePianoState.CLOSED
        # Even after a failure (no audio output) the process stays alive until this command.
        self._host.shutdown()
