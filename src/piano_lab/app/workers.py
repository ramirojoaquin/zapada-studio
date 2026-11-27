"""Trabajo fuera del hilo de la interfaz: lectura de archivos y precálculo en un QThreadPool propio, con el
resultado devuelto por señales al hilo de la interfaz.

El pool deja margen: la máquina la comparten otros procesos y el GIL de Python 3.12 serializa el Python puro, así
que conviene pocos hilos que pasan casi todo el tiempo en E/S, numpy o Qt (que sueltan el GIL)."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

logger = logging.getLogger(__name__)

MAX_BACKGROUND_THREADS = 4


def background_thread_count(cpu_count: int | None) -> int:
    """Un cuarto de los núcleos, entre 1 y MAX_BACKGROUND_THREADS: deja el resto a la interfaz, a mpv y a la máquina."""
    return max(1, min(MAX_BACKGROUND_THREADS, (cpu_count or 1) // 4))


_pool: QThreadPool | None = None


def background_pool() -> QThreadPool:
    """Al salir, `wait_for_background_work` espera a que termine lo que está corriendo."""
    global _pool
    if _pool is None:
        _pool = QThreadPool()
        _pool.setObjectName("piano-lab-background")
        _pool.setMaxThreadCount(background_thread_count(os.cpu_count()))
    return _pool


class _Relay(QObject):
    """Creado en el hilo de la interfaz: lo que un hilo de trabajo emite acá llega encolado a ese hilo. No tiene
    padre: lo sostienen su dueño y los trabajos pendientes, así un trabajo nunca emite hacia un objeto borrado."""

    completed = Signal(object, int, object, str)


class _Job(QRunnable):
    def __init__(self, relay: _Relay, is_current: Callable[[int], bool], key: object, generation: int,
                 description: str, function: Callable, args: tuple) -> None:
        super().__init__()
        self.relay = relay
        self.is_current = is_current
        self.key = key
        self.generation = generation
        self.description = description
        self.function = function
        self.args = args

    def run(self) -> None:
        if not self.is_current(self.generation):
            return
        try:
            result = self.function(*self.args)
        except Exception as error:  # cualquier falla del trabajo se registra y se informa a la interfaz
            logger.exception("Falló en segundo plano: %s (%s)", self.description, self.key)
            self.relay.completed.emit(self.key, self.generation, None, str(error) or type(error).__name__)
            return
        self.relay.completed.emit(self.key, self.generation, result, "")


class LatestTask(QObject):
    """Una tarea en segundo plano de la que solo vale el último pedido: abrir otra obra (o pedir de nuevo) descarta
    el resultado del pedido anterior, y uno que todavía no empezó ya no corre.

    `finished(result)` y `failed(message)` llegan en el hilo de la interfaz y solo para el pedido vigente."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, description: str, parent: QObject | None = None, pool: QThreadPool | None = None) -> None:
        super().__init__(parent)
        self.description = description
        self.pool = pool or background_pool()
        self._relay = _Relay()
        self._relay.completed.connect(self._on_completed)
        self._generation = 0
        self.is_running = False

    def _is_current(self, generation: int) -> bool:
        return generation == self._generation

    def start(self, function: Callable, *args) -> None:
        self._generation += 1
        self.is_running = True
        self.pool.start(_Job(self._relay, self._is_current, None, self._generation, self.description, function, args))

    def cancel(self) -> None:
        """El resultado en curso se descarta; si todavía no arrancó, no corre."""
        self._generation += 1
        self.is_running = False

    def _on_completed(self, _key: object, generation: int, result: object, error: str) -> None:
        if generation != self._generation:
            return
        self.is_running = False
        if error:
            self.failed.emit(error)
        else:
            self.finished.emit(result)


class KeyedTasks(QObject):
    """Varias tareas independientes a la vez, una por clave (por ejemplo, una tesela del espectrograma): pedir
    una clave que ya está en curso no la repite, y `cancel_all` descarta todo lo pendiente."""

    finished = Signal(object, object)
    failed = Signal(object, str)

    def __init__(self, description: str, parent: QObject | None = None, pool: QThreadPool | None = None) -> None:
        super().__init__(parent)
        self.description = description
        self.pool = pool or background_pool()
        self._relay = _Relay()
        self._relay.completed.connect(self._on_completed)
        self._generation = 0
        self._pending: set = set()

    def _is_current(self, generation: int) -> bool:
        return generation == self._generation

    def is_pending(self, key: object) -> bool:
        return key in self._pending

    def submit(self, key: object, function: Callable, *args) -> bool:
        if key in self._pending:
            return False
        self._pending.add(key)
        self.pool.start(_Job(self._relay, self._is_current, key, self._generation, self.description, function, args))
        return True

    def cancel_all(self) -> None:
        self._generation += 1
        self._pending.clear()

    def _on_completed(self, key: object, generation: int, result: object, error: str) -> None:
        if generation != self._generation:
            return
        self._pending.discard(key)
        if error:
            self.failed.emit(key, error)
        else:
            self.finished.emit(key, result)


def wait_for_background_work() -> None:
    """Antes de destruir la interfaz: ningún trabajo en curso debe emitir hacia objetos ya borrados."""
    if _pool is not None:
        _pool.clear()
        _pool.waitForDone()
