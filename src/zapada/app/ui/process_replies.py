"""Lee las respuestas de un proceso auxiliar (mezclador, piano en vivo) en un hilo y las reenvía a una señal de Qt."""
from __future__ import annotations

from collections.abc import Callable
from multiprocessing.connection import Connection


def read_replies(connection: Connection, emit: Callable[[tuple], None]) -> None:
    """Reenvía cada respuesta de `connection` a `emit`; cuando el proceso se corta, emite ("ended",) y termina."""
    while True:
        try:
            reply = connection.recv()
        except (EOFError, OSError):
            emit(("ended",))
            return
        emit(reply)
