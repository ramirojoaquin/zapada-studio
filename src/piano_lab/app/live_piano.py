"""El piano en vivo dentro de la app: arranca una vez por ejecución el proceso del piano (piano_lab.live_piano_host),
que carga el SFZ sin bloquear la interfaz, y le pasa el reloj, las notas, la transposición, el loop, el volumen y
cuándo abrir o cerrar la salida de audio. Hasta que está listo (o si falla) la app sigue con el WAV renderizado."""
from __future__ import annotations

import logging
import multiprocessing
import os
import threading
from collections.abc import Callable
from enum import Enum
from multiprocessing.connection import Connection

from PySide6.QtCore import QObject, Signal

from piano_lab.app.clock import ClockState, PlaybackClock
from piano_lab.errors import ErrorInfo
from piano_lab.live_piano import BLOCK_FRAMES, PianoEvents
from piano_lab.live_piano_host import run_piano_process

logger = logging.getLogger(__name__)

SHUTDOWN_WAIT_SECONDS = 2.0

# Lo que devuelve un arranque: el extremo de la app del Pipe y cómo esperar (o forzar) el final del proceso.
HostLink = tuple[Connection, Callable[[float], None]]


def start_piano_process() -> HostLink:
    """Proceso creado con spawn (un fork de un proceso con hilos de Qt no es seguro), con su propio GIL."""
    context = multiprocessing.get_context("spawn")
    app_end, piano_end = context.Pipe()
    process = context.Process(target=run_piano_process, args=(piano_end, os.getpid()), name="piano-en-vivo",
                              daemon=True)
    process.start()
    piano_end.close()

    def finish(timeout: float) -> None:
        process.join(timeout)
        if process.is_alive():
            logger.warning("El proceso del piano en vivo no terminó en %.0f s: se lo termina", timeout)
            process.terminate()
            process.join(timeout)

    return app_end, finish


class LivePianoState(Enum):
    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    FAILED = "failed"
    CLOSED = "closed"


class LivePiano(QObject):
    """Estado del piano en vivo para la interfaz. `host_starter` se reemplaza en las pruebas (un hilo con un
    sintetizador y una salida falsos)."""

    ready = Signal()
    failed = Signal(object)
    _replied = Signal(object)

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None,
                 host_starter: Callable[[], HostLink] = start_piano_process) -> None:
        super().__init__(parent)
        self.clock = clock
        self.state = LivePianoState.IDLE
        self.error: ErrorInfo | None = None
        self.load_seconds = 0.0
        self.load_resident_bytes = 0.0
        self.output_latency = 0.0
        self.output_scheduling = ""
        self.events: PianoEvents | None = None
        self.transpose = 0
        self.loop: tuple[float, float] | None = None
        self.gain = 0.0
        self.is_active = False
        self._host_starter = host_starter
        self._connection: Connection | None = None
        self._finish: Callable[[float], None] | None = None
        self._is_output_open = False
        self._replied.connect(self._on_reply)

    def is_ready(self) -> bool:
        return self.state == LivePianoState.READY

    def is_loading(self) -> bool:
        return self.state == LivePianoState.LOADING

    def start_loading(self) -> None:
        """Una sola vez por ejecución. Las órdenes que se manden mientras carga esperan en el Pipe."""
        if self.state != LivePianoState.IDLE:
            return
        self.state = LivePianoState.LOADING
        self._connection, self._finish = self._host_starter()
        threading.Thread(target=self._read_replies, args=(self._connection,), name="respuestas-del-piano",
                         daemon=True).start()
        self.clock.listener = self._send_clock
        self._send_clock(self.clock.state(), self.clock.duration)
        self._send(("events", self.events))
        self._send(("transpose", self.transpose))
        self._send(("loop", self.loop))
        self._send(("gain", self.gain))

    def _read_replies(self, connection: Connection) -> None:
        while True:
            try:
                reply = connection.recv()
            except (EOFError, OSError):
                self._replied.emit(("ended",))
                return
            self._replied.emit(reply)

    def _on_reply(self, reply: tuple) -> None:
        name, *arguments = reply
        if name == "ready":
            self._on_loaded(*arguments)
        elif name == "failed":
            self._is_output_open = False
            self.is_active = False
            self._fail(arguments[0])
        elif name == "opened":
            self.output_latency, self.output_scheduling = arguments
            logger.info("Salida del piano en vivo abierta: bloque de %d cuadros, latencia %.1f ms, %s", BLOCK_FRAMES,
                        self.output_latency * 1000, self.output_scheduling)
        elif name == "closed":
            logger.info("Salida del piano en vivo cerrada: %d bloques, %d vacíos de buffer", *arguments)
        elif name == "ended" and self.state in (LivePianoState.LOADING, LivePianoState.READY):
            self._fail(ErrorInfo("live-piano-process-ended"))

    def _on_loaded(self, seconds: float, resident_bytes: float) -> None:
        if self.state != LivePianoState.LOADING:
            return
        self.load_seconds, self.load_resident_bytes = seconds, resident_bytes
        logger.info("Piano en vivo listo en %.1f s (memoria máxima +%.0f MB)", seconds, resident_bytes / 1e6)
        self.state = LivePianoState.READY
        self.ready.emit()
        if self.is_active:
            self._open_output()

    def _fail(self, info: ErrorInfo) -> None:
        logger.error("Piano en vivo no disponible: %s", info)
        self.state = LivePianoState.FAILED
        self.error = info
        self.failed.emit(info)

    def _send(self, command: tuple) -> None:
        if self._connection is None or self.state not in (LivePianoState.LOADING, LivePianoState.READY):
            return
        try:
            self._connection.send(command)
        except (BrokenPipeError, OSError) as error:
            logger.error("No se pudo hablar con el proceso del piano en vivo (%s): %s", command[0], error)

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

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self.loop = loop
        self._send(("loop", loop))

    def set_gain(self, gain: float) -> None:
        self.gain = gain
        self._send(("gain", gain))

    def set_active(self, is_active: bool) -> None:
        """Abre la salida de audio mientras el piano tiene que sonar y la cierra cuando no."""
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
        if self._connection is not None:
            # Aunque haya fallado (sin salida de audio), el proceso sigue vivo hasta esta orden.
            try:
                self._connection.send(("shutdown",))
            except (BrokenPipeError, OSError) as error:
                logger.info("El proceso del piano en vivo ya había terminado: %s", error)
        if self._finish is not None:
            self._finish(SHUTDOWN_WAIT_SECONDS)
            self._finish = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None
