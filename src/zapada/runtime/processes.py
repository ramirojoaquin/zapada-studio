"""Procesos hijos de la app: que terminen solos si la app muere."""
from __future__ import annotations

import os
import threading
import time

PARENT_WATCH_SECONDS = 1.0


def exit_with_parent(parent_pid: int) -> None:
    """Para el arranque de un proceso hijo de la app: un hilo vigila que os.getppid() siga siendo la app y, si la app
    murió (aunque sea abruptamente), el trabajador termina. Recibe el pid de la app para cubrir también una muerte
    previa al arranque del trabajador."""

    def exit_when_parent_gone() -> None:
        while os.getppid() == parent_pid:
            time.sleep(PARENT_WATCH_SECONDS)
        os._exit(0)

    threading.Thread(target=exit_when_parent_gone, name="vigilante-del-padre", daemon=True).start()
