"""El mezclador de pistas dentro de la app: arranca una vez por ejecución el proceso del mezclador (zapada.mix_host) y
le pasa las órdenes; sus respuestas llegan como señales de Qt en el hilo de la interfaz. La lógica de qué suena y
cuándo vive en PlayerController; esto es solo el enlace con el proceso."""
from __future__ import annotations

import logging
import multiprocessing
import os
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection

from PySide6.QtCore import QObject, Signal

from zapada.mix_host import run_mix_process

logger = logging.getLogger(__name__)

SHUTDOWN_WAIT_SECONDS = 2.0

# Lo que devuelve un arranque: el extremo de la app del Pipe y cómo esperar (o forzar) el final del proceso.
HostLink = tuple[Connection, Callable[[float], None]]


def start_mix_process() -> HostLink:
    """Proceso creado con spawn (un fork de un proceso con hilos de Qt no es seguro), con su propio GIL."""
    context = multiprocessing.get_context("spawn")
    app_end, mixer_end = context.Pipe()
    process = context.Process(target=run_mix_process, args=(mixer_end, os.getpid()), name="mezclador", daemon=True)
    process.start()
    mixer_end.close()

    def finish(timeout: float) -> None:
        process.join(timeout)
        if process.is_alive():
            logger.warning("El proceso del mezclador no terminó en %.0f s: se lo termina", timeout)
            process.terminate()
            process.join(timeout)

    return app_end, finish


class TrackMixer(QObject):
    """Enlace con el proceso del mezclador. `host_starter` se reemplaza en las pruebas (un hilo con la salida nula)."""

    loaded = Signal(float)
    failed = Signal(object)
    opened = Signal(float)
    position_reported = Signal(float, float, dict, tuple)
    ended = Signal()
    _replied = Signal(object)

    def __init__(self, parent: QObject | None = None, host_starter: Callable[[], HostLink] = start_mix_process) -> None:
        super().__init__(parent)
        self._host_starter = host_starter
        self._connection: Connection | None = None
        self._finish: Callable[[float], None] | None = None
        self.is_closed = False
        self.output_latency = 0.0
        self._replied.connect(self._on_reply)

    def _ensure_started(self) -> bool:
        if self.is_closed:
            return False
        if self._connection is None:
            self._connection, self._finish = self._host_starter()
            threading.Thread(target=self._read_replies, args=(self._connection,), name="respuestas-del-mezclador",
                             daemon=True).start()
        return True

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
        if name == "position":
            self.position_reported.emit(*arguments)
        elif name == "loaded":
            self.loaded.emit(arguments[0])
        elif name == "failed":
            self.failed.emit(arguments[0])
        elif name == "opened":
            self.output_latency, scheduling = arguments
            logger.info("Salida de la mezcla abierta: latencia %.1f ms, %s", self.output_latency * 1000, scheduling)
            self.opened.emit(self.output_latency)
        elif name == "closed":
            blocks, underflows, max_busy = arguments
            logger.info("Salida de la mezcla cerrada: %d bloques, %d vacíos de buffer, callback más lento %.1f ms",
                        blocks, underflows, max_busy * 1000)
        elif name == "ended" and not self.is_closed:
            logger.error("El proceso del mezclador terminó solo")
            self._forget_process()
            self.ended.emit()

    def _forget_process(self) -> None:
        """El proceso murió: se lo recoge y se suelta el Pipe, así la próxima orden arranca uno nuevo."""
        if self._finish is not None:
            self._finish(SHUTDOWN_WAIT_SECONDS)
            self._finish = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def send(self, *command) -> None:
        """Manda una orden (ver zapada.mix_host); arranca el proceso la primera vez."""
        if not self._ensure_started():
            return
        try:
            self._connection.send(command)
        except (BrokenPipeError, OSError) as error:
            logger.error("No se pudo hablar con el proceso del mezclador (%s): %s", command[0], error)

    def is_started(self) -> bool:
        return self._connection is not None

    def shutdown(self) -> None:
        self.is_closed = True
        if self._connection is not None:
            try:
                self._connection.send(("shutdown",))
            except (BrokenPipeError, OSError) as error:
                logger.info("El proceso del mezclador ya había terminado: %s", error)
        if self._finish is not None:
            self._finish(SHUTDOWN_WAIT_SECONDS)
            self._finish = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None
