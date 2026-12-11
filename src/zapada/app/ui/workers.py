"""Work outside the interface thread: file reading and precomputation in its own QThreadPool, with the result
returned by signals to the interface thread.

The pool leaves headroom: the machine is shared with other processes and the GIL of Python 3.12 serializes pure
Python, so few threads that spend almost all their time in I/O, numpy or Qt (which release the GIL) are
preferable."""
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
    """A quarter of the cores, between 1 and MAX_BACKGROUND_THREADS: leaves the rest to the interface, mpv and the
    machine."""
    return max(1, min(MAX_BACKGROUND_THREADS, (cpu_count or 1) // 4))


_pool: QThreadPool | None = None


def background_pool() -> QThreadPool:
    """On exit, `wait_for_background_work` waits for what is running to finish."""
    global _pool
    if _pool is None:
        _pool = QThreadPool()
        _pool.setObjectName("zapada-background")
        _pool.setMaxThreadCount(background_thread_count(os.cpu_count()))
    return _pool


class _Relay(QObject):
    """Created on the interface thread: what a worker thread emits here arrives queued on that thread. It is a single
    one for the whole process and this module holds it: jobs keep no Qt object, because dropping the last
    reference to a Qt wrapper from a worker thread destroys it outside the interface thread and corrupts
    Shiboken's wrapper registry (shutdown with SIGSEGV in `unregisterWrapper`)."""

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
    """From any thread (mpv's event thread, for example): calls the method on the interface thread if its owner is
    still alive. The caller keeps only a `WeakMethod`, never the Qt object: the last reference to a wrapper cannot
    be dropped on another thread."""
    _shared_relay().posted.emit(method_ref, arguments)


class _Generation:
    """Number of a task's current request, shared with its jobs without giving them the owning Qt object."""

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
        except Exception as error:  # any job failure is logged and reported to the interface
            logger.exception("Failed in the background: %s (%s)", self.description, self.key)
            relay.completed.emit(self.owner_ref, self.key, self.generation, None, str(error) or type(error).__name__)
            return
        relay.completed.emit(self.owner_ref, self.key, self.generation, result, "")


class LatestTask(QObject):
    """A background task of which only the latest request matters: opening another work (or asking again) discards
    the result of the previous request, and one that has not started yet no longer runs.

    `finished(result)` and `failed(message)` arrive on the interface thread and only for the current request."""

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
        """The result in progress is discarded; if it has not started yet, it does not run."""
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
    """Several independent tasks at once, one per key (for example, a spectrogram tile): asking for a key that is
    already in progress does not repeat it, and `cancel_all` discards everything pending."""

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
    """Before destroying the interface: no job in progress must emit toward already deleted objects."""
    if _pool is not None:
        _pool.clear()
        _pool.waitForDone()
