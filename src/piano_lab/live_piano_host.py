"""Proceso del piano en vivo: el sintetizador, el planificador y la salida de audio corren en un proceso propio, con su
propio GIL. En el mismo proceso que la interfaz, el callback de audio esperaba el GIL detrás del repintado de Qt (hasta
40 ms con bloques de 5,3 ms) y vaciaba el buffer. Sin Qt.

La app manda órdenes por un Pipe de multiprocessing (tuplas: estado del reloj, eventos, transposición, loop, volumen,
abrir y cerrar la salida) y recibe respuestas (listo, falló, salida abierta o cerrada). El reloj llega como el mismo
ClockState inmutable de la app: está en tiempo monotónico del sistema, que es el mismo en los dos procesos, así la
compensación de latencia no cambia. Si la app muere, el proceso lo nota por el Pipe cerrado o por os.getppid()."""
from __future__ import annotations

import logging
import os
import resource
import time
from collections.abc import Callable
from multiprocessing.connection import Connection

from piano_lab.app.clock import ClockState
from piano_lab.audio_output import SoundDeviceOutput
from piano_lab.errors import CodedError
from piano_lab.live_piano import BLOCK_FRAMES, SAMPLE_RATE, LivePianoEngine
from piano_lab.sfizz_library import SfizzSynth, find_libsfizz, load_library
from piano_lab.soundfont import PIANO_POLYPHONY, PIANO_RESAMPLING_QUALITY, find_piano_sfz

logger = logging.getLogger(__name__)

# Cuadros de cada muestra que quedan en memoria (el resto se lee del disco mientras suena): 8192 a 48 kHz son 170 ms,
# de sobra para que el hilo de lectura de sfizz llegue con el FLAC siguiente.
PRELOAD_FRAMES = 8192
PARENT_WATCH_SECONDS = 0.5
# Tope de CPU continua de un hilo de tiempo real (lo exige rtkit, y si el hilo de audio se colgara el kernel corta el
# proceso del piano en vez de la máquina).
REALTIME_CPU_LIMIT_MICROSECONDS = 200_000


def load_sfizz_synth() -> SfizzSynth:
    """Crea el sintetizador y carga el piano abierto; lanza CodedError con el motivo si falta algo."""
    library_path = find_libsfizz()
    if library_path is None:
        raise CodedError("live-piano-library-missing")
    sfz = find_piano_sfz()
    if sfz is None:
        raise CodedError("live-piano-sfz-missing")
    synth = SfizzSynth(load_library(library_path), SAMPLE_RATE, BLOCK_FRAMES)
    synth.configure(PIANO_POLYPHONY, PRELOAD_FRAMES, PIANO_RESAMPLING_QUALITY)
    synth.load(sfz)
    return synth


class MirroredClock:
    """Copia del reloj de la app dentro del proceso del piano: el último ClockState y la duración recibidos."""

    def __init__(self) -> None:
        self.duration = 0.0
        self._state = ClockState()

    def state(self) -> ClockState:
        return self._state

    def adopt(self, state: ClockState, duration: float) -> None:
        self.duration = duration
        self._state = state


class PianoHost:
    """Aplica las órdenes de la app al motor y a la salida; devuelve la respuesta de las que la tienen."""

    def __init__(self, synth, output_factory: Callable[..., SoundDeviceOutput]) -> None:
        self.synth = synth
        self.clock = MirroredClock()
        self.engine = LivePianoEngine(synth, self.clock)
        self._output_factory = output_factory
        self._events = None
        self.output: SoundDeviceOutput | None = None

    def handle(self, command: tuple) -> tuple | None:
        name, *arguments = command
        if name == "clock":
            self.clock.adopt(*arguments)
        elif name == "events":
            self._events = arguments[0]
            self.engine.post_events(self._events)
        elif name == "transpose":
            self.engine.post_transpose(*arguments)
        elif name == "loop":
            self.engine.post_loop(*arguments)
        elif name == "gain":
            self.engine.post_gain(*arguments)
        elif name == "open":
            return self._open_output()
        elif name == "close":
            return self._close_output()
        else:
            raise ValueError(f"Orden desconocida para el piano en vivo: {name}")
        return None

    def _open_output(self) -> tuple:
        if self.output is not None:
            return ("opened", self.output.latency, self.output.scheduling)
        # Lo que quedó sonando al cerrar la salida no sigue al volver: se arranca de cero en la posición actual.
        self.engine.post_events(self._events)
        output = self._output_factory(self.engine.render, SAMPLE_RATE, BLOCK_FRAMES)
        try:
            output.start()
        except CodedError as error:
            return ("failed", error.info)
        self.output = output
        return ("opened", output.latency, output.scheduling)

    def _close_output(self) -> tuple:
        output, self.output = self.output, None
        if output is None:
            return ("closed", 0, 0)
        output.stop()
        return ("closed", output.blocks, output.underflows)

    def close(self) -> None:
        self._close_output()
        self.synth.close()


def serve_piano(connection: Connection, parent_pid: int, synth_loader: Callable[[], object],
                output_factory: Callable[..., SoundDeviceOutput]) -> None:
    """Carga el piano, avisa si quedó listo o por qué no, y atiende órdenes hasta "shutdown", el cierre del Pipe o la
    muerte de la app. Corre en el proceso del piano (y en un hilo en las pruebas)."""
    began = time.perf_counter()
    resident_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    try:
        synth = synth_loader()
    except CodedError as error:
        connection.send(("failed", error.info))
        return
    resident_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    connection.send(("ready", time.perf_counter() - began, (resident_after - resident_before) * 1024.0))
    host = PianoHost(synth, output_factory)
    try:
        while True:
            if not connection.poll(PARENT_WATCH_SECONDS):
                if os.getppid() != parent_pid:
                    logger.warning("La app terminó sin cerrar el piano en vivo: se cierra solo")
                    return
                continue
            command = connection.recv()
            if command[0] == "shutdown":
                return
            reply = host.handle(command)
            if reply is not None:
                connection.send(reply)
    except EOFError:
        logger.warning("Se cerró la conexión con la app: el piano en vivo termina")
    finally:
        host.close()


def run_piano_process(connection: Connection, parent_pid: int) -> None:
    """Punto de entrada del proceso del piano (multiprocessing "spawn")."""
    resource.setrlimit(resource.RLIMIT_RTTIME, (REALTIME_CPU_LIMIT_MICROSECONDS, REALTIME_CPU_LIMIT_MICROSECONDS))
    serve_piano(connection, parent_pid, load_sfizz_synth, SoundDeviceOutput)
