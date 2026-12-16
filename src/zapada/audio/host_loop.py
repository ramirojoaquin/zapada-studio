"""The service loop shared by the audio helper processes (live piano and mixer): serves commands received over a Pipe
until "shutdown", the closing of the Pipe or the death of the app that started the process."""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from multiprocessing.connection import Connection

logger = logging.getLogger(__name__)

PARENT_WATCH_SECONDS = 0.5
SHUTDOWN_COMMAND = "shutdown"


def send_replies(connection: Connection, reply: object | None) -> None:
    """Sends a reply, each reply of a list, or nothing for None."""
    if reply is None:
        return
    for item in reply if isinstance(reply, list) else [reply]:
        connection.send(item)


def serve_connection(connection: Connection, parent_pid: int, handle: Callable[[tuple], object | None], *,
                     process_name: str, poll_seconds: float | Callable[[], float] = PARENT_WATCH_SECONDS,
                     report: Callable[[float], object | None] | None = None) -> None:
    """Receives commands and sends back what `handle` returns (nothing for None, each one for a list). With `report`, it
    is called on every turn with the monotonic time and its result is sent too (the mixer's position). `poll_seconds`
    is how long each turn waits for a command, or a function asked on every turn. Returns when the app says
    "shutdown", closes the Pipe, or dies (its pid is no longer the parent's). Its end of the Pipe is closed on the
    way out, so the reader of the app gets the end of the stream even when the host is a thread of the same process."""
    last_parent_check = time.monotonic()
    try:
        while True:
            if connection.poll(poll_seconds() if callable(poll_seconds) else poll_seconds):
                command = connection.recv()
                if command[0] == SHUTDOWN_COMMAND:
                    return
                send_replies(connection, handle(command))
            now = time.monotonic()
            if report is not None:
                send_replies(connection, report(now))
            if now - last_parent_check >= PARENT_WATCH_SECONDS:
                last_parent_check = now
                if os.getppid() != parent_pid:
                    logger.warning("The app ended without closing the %s: it closes itself", process_name)
                    return
    except (EOFError, BrokenPipeError):
        logger.warning("The connection with the app closed: the %s ends", process_name)
    finally:
        connection.close()
