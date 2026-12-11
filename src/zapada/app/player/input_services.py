"""The practice input services, shared by the whole app: the MIDI ports (`MidiService`) and the microphone with its
pitch measurement (`MicrophoneService`). The waiting mode, the live staff, the voice viewer, the settings and the
calibration use them; each one asks for the input with its name and releases it when done."""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from zapada.audio.audio_input import AudioInput
from zapada.audio.midi_io import AUTO_PORT, NO_PORT, MidiBackend, MidiIO, NoteEvent, RtMidiBackend
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.tuning import PitchDetector
from zapada.audio.voice_pitch import PitchAnalyzer, SungPitch
from zapada.errors import CodedError, ErrorInfo

logger = logging.getLogger(__name__)

PORT_POLL_INTERVAL_MS = 1500
VOICE_INPUT_OWNER = "voice"  # the voice viewer ("My voice") and the waiting mode share the same microphone
# Audio blocks waiting for the analysis: if more pile up (the machine cannot keep up) the old ones are dropped.
MAX_PENDING_BLOCKS = 40
STOP_JOIN_SECONDS = 2.0


class MidiService(QObject):
    """The MIDI ports of the app. Nothing opens until `acquire_input`: without the waiting mode or the live staff the
    app does not touch MIDI. `note_received` always arrives in the UI thread even though rtmidi calls from its own."""

    note_received = Signal(object)
    pedal_changed = Signal(object)
    status_changed = Signal()
    _note_from_thread = Signal(object)
    _pedal_from_thread = Signal(object)

    def __init__(self, backend_factory: Callable[[], MidiBackend] = RtMidiBackend,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend_factory = backend_factory
        self._io: MidiIO | None = None
        self._unavailable = ErrorInfo()
        self._input_choice = AUTO_PORT
        self._output_choice = NO_PORT
        self._owners: dict[str, bool] = {}  # who has the input open and whether it also asked for the output
        self._note_from_thread.connect(self.note_received)
        self._pedal_from_thread.connect(self.pedal_changed)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(PORT_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self.refresh)

    def configure(self, input_choice: str, output_choice: str) -> None:
        self._input_choice = input_choice
        self._output_choice = output_choice
        if self._poll_timer.isActive() and self._io is not None:
            self._io.choose(input_choice, self._effective_output_choice())
            self.status_changed.emit()

    def acquire_input(self, owner: str, with_output: bool = False) -> None:
        """A MIDI user (the waiting mode, the staff) asks for the input open. The ports open with the first one and
        close when the last one releases them; the output only opens if one of them asked for it (`with_output`): the
        staff never sends anything to a synthesizer."""
        was_output_needed = self._needs_output()
        self._owners[owner] = with_output
        if self._poll_timer.isActive():
            if self._needs_output() != was_output_needed and self._io is not None:
                self._io.choose(self._input_choice, self._effective_output_choice())
                self.status_changed.emit()
            return
        if self._io is None:
            try:
                self._io = MidiIO(self._backend_factory(), self._note_from_thread.emit, self._pedal_from_thread.emit)
            except CodedError as error:
                self._unavailable = error.info
                self.status_changed.emit()
                return
        self._io.choose(self._input_choice, self._effective_output_choice())
        self._poll_timer.start()
        self.status_changed.emit()

    def release_input(self, owner: str) -> None:
        """Releases what `owner` asked for; with the last one, closes the ports. If the one left does not use the
        output, closes it."""
        if owner not in self._owners:
            return
        was_output_needed = self._needs_output()
        del self._owners[owner]
        if self._owners:
            if self._needs_output() != was_output_needed and self._io is not None:
                self._io.choose(self._input_choice, self._effective_output_choice())
                self.status_changed.emit()
            return
        self._poll_timer.stop()
        if self._io is not None:
            self._io.close()
        self.status_changed.emit()

    def is_input_open(self) -> bool:
        return self._poll_timer.isActive()

    def _needs_output(self) -> bool:
        return any(self._owners.values())

    def _effective_output_choice(self) -> str:
        return self._output_choice if self._needs_output() else NO_PORT

    def refresh(self) -> None:
        if self._io is not None and self._io.refresh():
            self.status_changed.emit()

    def errors(self) -> list[ErrorInfo]:
        if self._unavailable:
            return [self._unavailable]
        if self._io is None:
            return []
        return [error for error in (self._io.input_error, self._io.output_error) if error]

    def input_name(self) -> str:
        return self._io.input_name if self._io is not None else ""

    def has_output(self) -> bool:
        return self._io is not None and self._io.has_output()

    def send(self, event: NoteEvent, channel: int = 0) -> None:
        if self._io is not None:
            self._io.send(event, channel)

    def silence_output(self) -> None:
        if self._io is not None:
            self._io.silence_output()


class MicrophoneService(QObject):
    """The practice microphone: it opens the shared audio input (`AudioInput`, a single device) while someone asks for
    it ("My voice", the waiting mode) and measures the pitch in a separate thread, without blocking the audio thread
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
        self._detector = PitchDetector()  # loaded once and kept loaded while the app lives
        self._owners: set[str] = set()
        self._blocks: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._candidates: tuple[int, ...] = ()
        self.error = ErrorInfo()
        self._reading_from_thread.connect(self._on_reading)

    def is_listening(self) -> bool:
        return bool(self._owners)

    def is_idle(self) -> bool:
        """Every block received so far is analyzed and its reading, if any, already posted to the UI thread."""
        return self._blocks.unfinished_tasks == 0

    def set_candidates(self, candidates: tuple[int, ...]) -> None:
        """Expected notes of the acoustic piano (empty: a single pitch is measured)."""
        self._candidates = candidates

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
        self._candidates = ()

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
                reading = analyzer.push(block, sample_rate, arrival, self._candidates)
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
        self.pitch_received.emit(SungPitch(position, reading.midi, reading.level_db, reading.present))
