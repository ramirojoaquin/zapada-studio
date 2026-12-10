"""Reads the replies of an auxiliary process (mixer, live piano) in a thread and forwards them to a Qt signal."""
from __future__ import annotations

from collections.abc import Callable
from multiprocessing.connection import Connection


def read_replies(connection: Connection, emit: Callable[[tuple], None]) -> None:
    """Forward each reply of `connection` to `emit`; when the process ends, emit ("ended",) and stop."""
    while True:
        try:
            reply = connection.recv()
        except (EOFError, OSError):
            emit(("ended",))
            return
        emit(reply)
