"""Trabajo fuera del hilo de la interfaz: lectura de archivos y precálculo en un QThreadPool propio, con el
resultado devuelto por señales al hilo de la interfaz.

El pool deja margen: la máquina la comparten otros procesos y el GIL de Python 3.12 serializa el Python puro, así
que conviene pocos hilos que pasan casi todo el tiempo en E/S, numpy o Qt (que sueltan el GIL)."""
from __future__ import annotations

import logging
import os
import threading
import weakref
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QThreadPool, Signal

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
        _pool.setObjectName("zapada-background")
        _pool.setMaxThreadCount(background_thread_count(os.cpu_count()))
    return _pool


class _Relay(QObject):
    """Creado en el hilo de la interfaz: lo que un hilo de trabajo emite acá llega encolado a ese hilo. Es uno solo
    para todo el proceso y lo sostiene este módulo: los trabajos no guardan ningún objeto de Qt, porque soltar la
    última referencia a un envoltorio de Qt desde un hilo de trabajo lo destruye fuera del hilo de la interfaz y
    corrompe el registro de envoltorios de Shiboken (cierre con SIGSEGV en `unregisterWrapper`)."""

    completed = Signal(object, object, int, object, str)
    posted = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.completed.connect(self._deliver)
        self.posted.connect(self._call)

    @staticmethod
    def _call(method_ref: Callable, arguments: tuple) -> None:
        method = method_ref()
        if method is not None:
            method(*arguments)

    @staticmethod
    def _deliver(owner_ref: Callable, key: object, generation: int, result: object, error: str) -> None:
        deliver = owner_ref()
        if deliver is not None:
            deliver(key, generation, result, error)


_relay: _Relay | None = None
_relay_lock = threading.Lock()


def _shared_relay() -> _Relay:
    """Created on the first request, which can come from any thread: `post_to_main_thread` may run in the mpv event
    thread before any task exists. The relay is always moved to the application thread; left in the thread that
    created it, every later delivery would be queued to a thread without an event loop and never arrive."""
    global _relay
    with _relay_lock:
        if _relay is None:
            relay = _Relay()
            application = QCoreApplication.instance()
            if application is not None and relay.thread() is not application.thread():
                relay.moveToThread(application.thread())
            _relay = relay
    return _relay


def _reject_qt_bound_method(function: Callable) -> None:
    """A job that holds a bound method of a QObject keeps a reference to its Python wrapper in a worker thread; see
    `_Relay` for why that can crash on exit."""
    if isinstance(getattr(function, "__self__", None), QObject):
        raise TypeError(f"{function!r} is bound to a Qt object: use a module function or a staticmethod")


def post_to_main_thread(method_ref: weakref.WeakMethod, *arguments: object) -> None:
    """Desde cualquier hilo (el de eventos de mpv, por ejemplo): llama al método en el hilo de la interfaz si su
    dueño sigue vivo. Quien llama guarda solo un `WeakMethod`, nunca el objeto de Qt: la última referencia a un
    envoltorio no puede soltarse en otro hilo."""
    _shared_relay().posted.emit(method_ref, arguments)


class _Generation:
    """Número del pedido vigente de una tarea, compartido con sus trabajos sin darles el objeto de Qt dueño."""

    def __init__(self) -> None:
        self.value = 0


class _Job(QRunnable):
    def __init__(self, owner_ref: Callable, generation_token: _Generation, key: object, generation: int,
                 description: str, function: Callable, args: tuple) -> None:
        super().__init__()
        self.owner_ref = owner_ref
        self.generation_token = generation_token
        self.key = key
        self.generation = generation
        self.description = description
        self.function = function
        self.args = args

    def run(self) -> None:
        if self.generation != self.generation_token.value:
            return
        relay = _shared_relay()
        try:
            result = self.function(*self.args)
        except Exception as error:  # cualquier falla del trabajo se registra y se informa a la interfaz
            logger.exception("Falló en segundo plano: %s (%s)", self.description, self.key)
            relay.completed.emit(self.owner_ref, self.key, self.generation, None, str(error) or type(error).__name__)
            return
        relay.completed.emit(self.owner_ref, self.key, self.generation, result, "")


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
        _shared_relay()
        self._generation = _Generation()
        self._owner_ref = weakref.WeakMethod(self._on_completed)
        self.is_running = False

    def start(self, function: Callable, *args) -> None:
        _reject_qt_bound_method(function)
        self._generation.value += 1
        self.is_running = True
        self.pool.start(_Job(self._owner_ref, self._generation, None, self._generation.value, self.description,
                             function, args))

    def cancel(self) -> None:
        """El resultado en curso se descarta; si todavía no arrancó, no corre."""
        self._generation.value += 1
        self.is_running = False

    def _on_completed(self, _key: object, generation: int, result: object, error: str) -> None:
        if generation != self._generation.value:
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
        _shared_relay()
        self._generation = _Generation()
        self._owner_ref = weakref.WeakMethod(self._on_completed)
        self._pending: set = set()

    def is_pending(self, key: object) -> bool:
        return key in self._pending

    def submit(self, key: object, function: Callable, *args) -> bool:
        _reject_qt_bound_method(function)
        if key in self._pending:
            return False
        self._pending.add(key)
        self.pool.start(_Job(self._owner_ref, self._generation, key, self._generation.value, self.description,
                             function, args))
        return True

    def cancel_all(self) -> None:
        self._generation.value += 1
        self._pending.clear()

    def _on_completed(self, key: object, generation: int, result: object, error: str) -> None:
        if generation != self._generation.value:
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
