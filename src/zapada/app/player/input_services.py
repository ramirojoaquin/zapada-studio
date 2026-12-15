"""The practice input service, shared by the whole app: the microphone with its pitch measurement
(`MicrophoneService`). The voice viewer, the settings and the calibration use it; each one asks for the input with its
name and releases it when done."""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QObject, Signal

from zapada.audio.audio_input import AudioInput
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.tuning import PitchDetector
from zapada.audio.voice_pitch import PitchAnalyzer, SungPitch
from zapada.errors import CodedError, ErrorInfo

logger = logging.getLogger(__name__)

VOICE_INPUT_OWNER = "voice"  # the voice viewer ("My voice")
# Audio blocks waiting for the analysis: if more pile up (the machine cannot keep up) the old ones are dropped.
MAX_PENDING_BLOCKS = 40
STOP_JOIN_SECONDS = 2.0


class MicrophoneService(QObject):
    """The practice microphone: it opens the shared audio input (`AudioInput`, a single device) while someone asks for
    it ("My voice") and measures the pitch in a separate thread, without blocking the audio thread
    or the interface. `pitch_received` arrives in the UI thread with the reading at the work's position (minus the
    calibrated latency)."""

    pitch_received = Signal(object)
    status_changed = Signal()
    _reading_from_thread = Signal(object)

    def __init__(self, audio_input: AudioInput, clock: PlaybackClock, latency_seconds: Callable[[], float],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.audio_input = audio_input
        self.clock = clock
        self._latency_seconds = latency_seconds
        self._detector = PitchDetector(is_staged=False)  # loaded once and kept loaded while the app lives
        self._owners: set[str] = set()
        self._blocks: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.error = ErrorInfo()
        self._reading_from_thread.connect(self._on_reading)

    def is_listening(self) -> bool:
        return bool(self._owners)

    def acquire(self, owner: str) -> bool:
        """Asks for the microphone; False if it could not open (the error stays in `error`)."""
        if owner in self._owners:
            return True
        if not self._owners:
            self._start()
            if self._thread is None:
                return False
        self._owners.add(owner)
        self.status_changed.emit()
        return True

    def release(self, owner: str) -> None:
        if owner not in self._owners:
            return
        self._owners.discard(owner)
        if not self._owners:
            self._stop()
        self.status_changed.emit()

    def _start(self) -> None:
        self.error = ErrorInfo()
        try:
            self.audio_input.subscribe(self._on_block)
        except CodedError as error:
            self.error = error.info
            self.status_changed.emit()
            return
        self._blocks = queue.Queue()
        self._thread = threading.Thread(target=self._run, args=(self._blocks,), name="microphone-pitch", daemon=True)
        self._thread.start()

    def _stop(self) -> None:
        self.audio_input.unsubscribe(self._on_block)
        thread, self._thread = self._thread, None
        if thread is not None:
            self._blocks.put(None)
            thread.join(STOP_JOIN_SECONDS)

    def _on_block(self, block: np.ndarray, sample_rate: int) -> None:
        """Runs in the audio thread: it only queues the block with its arrival time."""
        if self._blocks.qsize() > MAX_PENDING_BLOCKS:
            try:
                self._blocks.get_nowait()
            except queue.Empty:
                logger.debug("the microphone analysis had already emptied the queue")
            else:
                self._blocks.task_done()
        self._blocks.put((block, sample_rate, time.monotonic()))

    def _run(self, blocks: queue.Queue) -> None:
        analyzer = PitchAnalyzer(self._detector)
        while True:
            pending = blocks.get()
            if pending is None:
                blocks.task_done()
                return
            block, sample_rate, arrival = pending
            try:
                reading = analyzer.push(block, sample_rate, arrival)
            except Exception:
                # One block that cannot be analyzed must not end the listening for the rest of the session.
                logger.exception("Could not analyze a microphone block")
                reading = None
            finally:
                blocks.task_done()
            if reading is not None:
                self._reading_from_thread.emit(reading)

    def _on_reading(self, reading: SungPitch) -> None:
        """Turns the time of the reading (monotonic clock) into the work's position with the current speed, minus the
        calibrated latency: it runs in the UI thread, the only one that reads the settings."""
        state = self.clock.state()
        sung_at = reading.time - self._latency_seconds()
        position = self.clock.now() - (time.monotonic() - sung_at) * state.speed
        self.pitch_received.emit(SungPitch(position, reading.midi, reading.level_db))
