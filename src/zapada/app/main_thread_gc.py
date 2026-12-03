"""Recolección de ciclos de basura solo en el hilo de la interfaz.

La recolección automática de Python corre en el hilo que hace la asignación que supera el umbral, y en la app hay
varios hilos de Python que asignan todo el tiempo: el de eventos de mpv, los que leen las respuestas del mezclador y
del piano en vivo, el QThreadPool de fondo. Los widgets quedan en ciclos de referencias por diseño (cada lambda o
closure conectada a una señal que menciona a su dueño, los observadores de mpv, los textos traducidos que se rehacen al
cambiar de idioma), así que un diálogo o una vista cerrados son basura cíclica con objetos Qt adentro. Si ese ciclo lo
libera un hilo de fondo, PySide difiere el borrado del objeto Qt al hilo principal sobre objetos que Qt ya destruyó y
el proceso termina con segfault en Shiboken::BindingManager::runDeletionInMainThread.

Por eso la app apaga la recolección automática y recolecta en el hilo principal con un QTimer, por generaciones y con
los mismos umbrales de Python: el costo es el mismo que el de la recolección automática, solo cambia el hilo."""
from __future__ import annotations

import gc
import logging
import threading

from PySide6.QtCore import QCoreApplication, QObject, QTimer

logger = logging.getLogger(__name__)

COLLECT_INTERVAL_MS = 250


def collect_due_generation() -> int:
    """Recolecta la generación que habría alcanzado la recolección automática con lo asignado desde la vuelta anterior
    (una ráfaga entre dos vueltas cuenta como las recolecciones jóvenes que habría disparado); devuelve los objetos
    liberados, 0 si ninguna generación lo pedía."""
    thresholds = gc.get_threshold()
    counts = gc.get_count()
    if counts[0] <= thresholds[0]:
        return 0
    generation = 0
    collections = counts[0] // (thresholds[0] + 1)
    while generation + 1 < len(counts):
        pending = counts[generation + 1] + collections
        if pending <= thresholds[generation + 1]:
            break
        generation += 1
        collections = pending // (thresholds[generation] + 1)
    return gc.collect(generation)


class MainThreadCollector(QObject):
    """Con la recolección automática apagada, revisa los umbrales cada COLLECT_INTERVAL_MS en el hilo principal."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(COLLECT_INTERVAL_MS)
        self._timer.timeout.connect(collect_due_generation)
        self._timer.start()
        gc.disable()


def install_main_thread_collector(application: QCoreApplication) -> MainThreadCollector:
    """Una vez por QApplication, desde el hilo principal."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("La recolección de basura se instala desde el hilo principal")
    existing = application.findChild(MainThreadCollector)
    if existing is not None:
        return existing
    logger.info("Recolección de basura automática apagada: se recolecta en el hilo principal cada %d ms",
                COLLECT_INTERVAL_MS)
    return MainThreadCollector(application)
