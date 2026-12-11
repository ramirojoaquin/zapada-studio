"""The app's child processes: they end on their own if the app dies."""
from __future__ import annotations

import os
import threading
import time

PARENT_WATCH_SECONDS = 1.0


def exit_with_parent(parent_pid: int) -> None:
    """For the start of a child process of the app: a thread checks that os.getppid() is still the app and, if the app
    died (even abruptly), the worker ends. It receives the app's pid to also cover a death before the worker started."""

    def exit_when_parent_gone() -> None:
        while os.getppid() == parent_pid:
            time.sleep(PARENT_WATCH_SECONDS)
        os._exit(0)

    threading.Thread(target=exit_when_parent_gone, name="vigilante-del-padre", daemon=True).start()
