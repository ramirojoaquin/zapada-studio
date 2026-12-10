"""Los servicios de entrada de la práctica, compartidos por toda la app: los puertos MIDI (`MidiService`) y el
micrófono con su medición de altura (`MicrophoneService`). Los usan el modo de espera, el pentagrama en vivo, el visor
de voz, los ajustes y la calibración; cada uno pide la entrada con su nombre y la suelta al terminar."""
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
VOICE_INPUT_OWNER = "voice"  # el visor de voz ("Mi voz") y el modo de espera comparten el mismo micrófono
# Bloques de audio que esperan al análisis: si se acumulan más (la máquina no da abasto) se descartan los viejos.
MAX_PENDING_BLOCKS = 40
STOP_JOIN_SECONDS = 2.0


class MidiService(QObject):
    """Los puertos MIDI de la app. No abre nada hasta `acquire_input`: sin modo de espera ni pentagrama en vivo la app no toca el MIDI.
    `note_received` llega siempre en el hilo de la interfaz aunque rtmidi llame desde el suyo."""

    note_received = Signal(object)
    pedal_changed = Signal(object)
    status_changed = Signal()
    _note_from_thread = Signal(object)
    _pedal_from_thread = Signal(object)

    def __init__(self, backend_factory: Callable[[], MidiBackend] = RtMidiBackend, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend_factory = backend_factory
        self._io: MidiIO | None = None
        self._unavailable = ErrorInfo()
        self._input_choice = AUTO_PORT
        self._output_choice = NO_PORT
        self._owners: dict[str, bool] = {}  # quién tiene la entrada abierta y si pidió también la salida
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
        """Un usuario del MIDI (el modo de espera, el pentagrama) pide la entrada abierta. Los puertos se abren con el
        primero y se cierran cuando el último los suelta; la salida solo se abre si alguno la pidió (`with_output`):
        el pentagrama nunca manda nada a un sintetizador."""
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
        """Suelta lo que pidió `owner`; con el último, cierra los puertos. Si el que queda no usa la salida, la cierra."""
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
    """El micrófono de la práctica: abre la entrada de audio compartida (`AudioInput`, un solo dispositivo) mientras
    alguien lo pide ("Mi voz", el modo de espera) y mide la altura en un hilo aparte, sin trabar el hilo de audio ni la
    interfaz. `pitch_received` llega en el hilo de la interfaz con la lectura en la posición de la obra (descontada la
    latencia calibrada)."""

    pitch_received = Signal(object)
    status_changed = Signal()
    _reading_from_thread = Signal(object)

    def __init__(self, audio_input: AudioInput, clock: PlaybackClock, latency_seconds: Callable[[], float],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.audio_input = audio_input
        self.clock = clock
        self._latency_seconds = latency_seconds
        self._detector = PitchDetector()  # se carga una vez y queda cargado mientras la app viva
        self._owners: set[str] = set()
        self._blocks: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._candidates: tuple[int, ...] = ()
        self.error = ErrorInfo()
        self._reading_from_thread.connect(self._on_reading)

    def is_listening(self) -> bool:
        return bool(self._owners)

    def set_candidates(self, candidates: tuple[int, ...]) -> None:
        """Notas esperadas del piano acústico (vacío: se mide una sola altura)."""
        self._candidates = candidates

    def acquire(self, owner: str) -> bool:
        """Pide el micrófono; False si no se pudo abrir (queda el error en `error`)."""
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
        """Corre en el hilo de audio: solo encola el bloque con su instante de llegada."""
        if self._blocks.qsize() > MAX_PENDING_BLOCKS:
            try:
                self._blocks.get_nowait()
            except queue.Empty:
                logger.debug("el análisis del micrófono ya había vaciado la cola")
        self._blocks.put((block, sample_rate, time.monotonic()))

    def _run(self, blocks: queue.Queue) -> None:
        analyzer = PitchAnalyzer(self._detector)
        while True:
            pending = blocks.get()
            if pending is None:
                return
            block, sample_rate, arrival = pending
            analyzer.latency_seconds = self._latency_seconds()
            reading = analyzer.push(block, sample_rate, arrival, self._candidates)
            if reading is not None:
                self._reading_from_thread.emit(reading)

    def _on_reading(self, reading: SungPitch) -> None:
        """Pasa el instante de la lectura (reloj monotónico) a la posición de la obra con la velocidad de ahora."""
        state = self.clock.state()
        position = self.clock.now() - (time.monotonic() - reading.time) * state.speed
        self.pitch_received.emit(SungPitch(position, reading.midi, reading.level_db, reading.present))
