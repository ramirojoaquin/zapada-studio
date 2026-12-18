"""One app per user: a second launch hands its files to the running window and leaves.

The first instance listens on a local socket named after the user (`QLocalServer`: a named pipe on Windows, a socket
file on the others). A later one connects, sends the absolute paths it was given (the system's "open with") as one
JSON line and waits for the running instance's "ok"; when it gets it, it exits. If nothing answers (no server, or a
stale socket left by a crash or a hung instance) the new one removes the socket and becomes the instance, so a dead app
never blocks the next start.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import logging
import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

logger = logging.getLogger(__name__)

SERVER_PREFIX = "zapada-studio-"
ACKNOWLEDGEMENT = b"ok\n"
CONNECT_TIMEOUT_MILLISECONDS = 500
ANSWER_TIMEOUT_MILLISECONDS = 3000
MAX_PATHS = 64


def server_name() -> str:
    """The socket's name: the same for every launch of this user with the same configuration folder, different between
    users of the same machine and between launches with their own ZAPADA_CONFIG_DIR (their settings are another app)."""
    user = str(os.getuid()) if hasattr(os, "getuid") else getpass.getuser()
    configuration = os.environ.get("ZAPADA_CONFIG_DIR", "")
    return SERVER_PREFIX + hashlib.sha256(f"{user}\n{configuration}".encode()).hexdigest()[:16]


def paths_from_arguments(arguments: list[str]) -> list[str]:
    """The files among the command line arguments, as absolute paths (the first instance runs in another folder)."""
    return [str(Path(argument).resolve()) for argument in arguments if not argument.startswith("-")
            and Path(argument).exists()][:MAX_PATHS]


def _wait_for_line(socket: QLocalSocket) -> bytes:
    """The next line the running instance sent, or b"" if none came in time. The answer may already be in the buffer
    when the wait for the write ends (on a Windows named pipe, waiting for the write reads what arrived), and then
    waiting for `readyRead` would only time out: look at the buffer before each wait."""
    deadline = time.monotonic() + ANSWER_TIMEOUT_MILLISECONDS / 1000
    while not socket.canReadLine():
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0 or not socket.waitForReadyRead(remaining):
            break
    return bytes(socket.readLine().data()) if socket.canReadLine() else b""


def send_to_running_instance(paths: list[str], name: str | None = None) -> bool:
    """Gives `paths` to the app that is already running; True only if it answered, so it will bring itself to the
    front and open them."""
    socket = QLocalSocket()
    socket.connectToServer(name or server_name())
    if not socket.waitForConnected(CONNECT_TIMEOUT_MILLISECONDS):
        return False
    socket.write(json.dumps({"paths": paths}).encode("utf-8") + b"\n")
    is_acknowledged = (socket.waitForBytesWritten(ANSWER_TIMEOUT_MILLISECONDS)
                       and _wait_for_line(socket) == ACKNOWLEDGEMENT)
    socket.disconnectFromServer()
    return is_acknowledged


class InstanceServer(QObject):
    """The running instance's end: `activation_requested(paths)` fires for each launch that reached it."""

    activation_requested = Signal(list)

    def __init__(self, name: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.name = name or server_name()
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept_connections)

    def listen(self) -> bool:
        """Starts listening, first removing the socket a dead instance left. False (logged) if it cannot: the app then
        runs without being single, which is better than not running."""
        QLocalServer.removeServer(self.name)
        if self._server.listen(self.name):
            return True
        logger.warning("The single instance socket %s could not be opened: %s", self.name,
                       self._server.errorString())
        return False

    def close(self) -> None:
        self._server.close()

    def _accept_connections(self) -> None:
        while (socket := self._server.nextPendingConnection()) is not None:
            socket.setParent(self)
            socket.readyRead.connect(lambda socket=socket: self._read(socket))
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read(socket)

    def _read(self, socket: QLocalSocket) -> None:
        if not socket.canReadLine():
            return
        line = bytes(socket.readLine().data()).decode("utf-8", errors="replace")
        # The server never closes first: on a Windows named pipe, closing drops the bytes the client has not read yet,
        # so the acknowledgement could be lost. The client closes after reading it and `disconnected` frees the socket.
        socket.write(ACKNOWLEDGEMENT)
        socket.flush()
        self.activation_requested.emit(self.paths_in(line))

    @staticmethod
    def paths_in(line: str) -> list[str]:
        """The paths of a message; a malformed one is logged and counts as a plain request to come to the front."""
        try:
            paths = json.loads(line)["paths"]
        except (ValueError, KeyError, TypeError):
            logger.warning("Ignored a malformed message to the running instance: %.80s", line)
            return []
        return [path for path in paths if isinstance(path, str)][:MAX_PATHS] if isinstance(paths, list) else []


def claim_single_instance(paths: list[str], name: str | None = None) -> InstanceServer | None:
    """At startup: None if another instance took `paths` and this one must exit; otherwise the server of this one."""
    if send_to_running_instance(paths, name):
        return None
    server = InstanceServer(name)
    server.listen()
    return server
