"""The app end of a helper process (the track mixer and the live piano): it starts the process once, sends it
commands through a Pipe and hands every reply to a callback from a reader thread. What each reply means stays with
its owner."""
from __future__ import annotations

import logging
import multiprocessing
import os
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection

from zapada.app.player.process_replies import read_replies

logger = logging.getLogger(__name__)

SHUTDOWN_WAIT_SECONDS = 2.0

# What a start returns: the app end of the Pipe and how to wait for (or force) the end of the process.
HostLink = tuple[Connection, Callable[[float], None]]


def start_host_process(target: Callable[[Connection, int], None], name: str) -> HostLink:
    """A process created with spawn (forking a process that has Qt threads is not safe), with its own GIL."""
    context = multiprocessing.get_context("spawn")
    app_end, host_end = context.Pipe()
    process = context.Process(target=target, args=(host_end, os.getpid()), name=name, daemon=True)
    process.start()
    host_end.close()

    def finish(timeout: float) -> None:
        process.join(timeout)
        if process.is_alive():
            logger.warning("The %s process did not end in %.0f s: terminating it", name, timeout)
            process.terminate()
            process.join(timeout)

    return app_end, finish


class HostProcess:
    """One helper process at a time. `starter` returns its link (tests replace it with a thread); `on_reply` is
    called from the reader thread, so owners pass the `emit` of a Qt signal to get the reply in the UI thread."""

    def __init__(self, name: str, starter: Callable[[], HostLink], on_reply: Callable[[object], None]) -> None:
        self.name = name
        self._starter = starter
        self._on_reply = on_reply
        self._connection: Connection | None = None
        self._finish: Callable[[float], None] | None = None
        self._reader: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._connection is not None

    def start(self) -> None:
        self._connection, self._finish = self._starter()
        self._reader = threading.Thread(target=read_replies, args=(self._connection, self._on_reply),
                                        name=f"{self.name}-replies", daemon=True)
        self._reader.start()

    def send(self, command: tuple) -> None:
        if self._connection is None:
            return
        try:
            self._connection.send(command)
        except (BrokenPipeError, OSError) as error:
            logger.error("Could not talk to the %s process (%s): %s", self.name, command[0], error)

    def forget(self) -> None:
        """Collects the process and releases the Pipe, so the next start launches a new one. The Pipe is closed only
        after the reader has seen the end of the stream: closing it under a reader blocked in `recv` breaks that read
        with an unexpected error instead of a clean end."""
        if self._finish is not None:
            self._finish(SHUTDOWN_WAIT_SECONDS)
            self._finish = None
        if self._reader is not None:
            self._reader.join(SHUTDOWN_WAIT_SECONDS)
            if self._reader.is_alive():
                logger.warning("The replies of the %s process did not end in %.0f s", self.name, SHUTDOWN_WAIT_SECONDS)
            self._reader = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def shutdown(self) -> None:
        """Asks the process to end and waits for it. It may have ended already: that is not an error."""
        if self._connection is not None:
            try:
                self._connection.send(("shutdown",))
            except (BrokenPipeError, OSError) as error:
                logger.info("The %s process had already ended: %s", self.name, error)
        self.forget()
