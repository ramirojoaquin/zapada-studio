"""Cola de importación (COMP-22): varias obras (una lista de reproducción, varios resultados de una búsqueda) se
importan en serie, cada una entera (bajar, procesar y esperar la decisión del modo) antes de empezar la siguiente.
Nunca se agrupan pasos por modelo entre obras (PERF-01): la cola de trabajos solo ve la importación en curso.

Lo que espera vive solo en la memoria de la app: al cerrarla se pierde (lo ya importado queda en la biblioteca)."""
from __future__ import annotations

import logging
import weakref
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.library.import_session import ImportSession, NewWorkRequest
from zapada.app.tasks.jobs import JobQueue

logger = logging.getLogger(__name__)


class ImportBatch(QObject):
    """`changed` se emite cuando cambia lo que espera o la importación en curso (el panel de trabajos lo muestra).
    `start_import` es un método de quien crea la cola: arranca una importación y devuelve su sesión (None si no pudo).
    Se guarda con referencia débil para no formar un ciclo con la ventana, que se libera en el acto al cerrarse."""

    changed = Signal()

    def __init__(self, queue: JobQueue, start_import: Callable[[NewWorkRequest], ImportSession | None],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self._start_import = weakref.WeakMethod(start_import)
        self.waiting: list[NewWorkRequest] = []
        self.current: ImportSession | None = None
        self.current_request: NewWorkRequest | None = None

    @property
    def is_busy(self) -> bool:
        return self.current is not None or bool(self.waiting)

    def add(self, requests: list[NewWorkRequest]) -> None:
        """Suma obras al final de la cola; si no hay una importación en curso, arranca la primera."""
        self.waiting.extend(requests)
        self.changed.emit()
        self._advance()

    def cancel_waiting(self, index: int) -> None:
        """Saca una obra que todavía no empezó."""
        if 0 <= index < len(self.waiting):
            del self.waiting[index]
            self.changed.emit()

    def cancel_current(self) -> None:
        """Cancela la importación en curso; sigue la próxima de la cola."""
        if self.current is None:
            return
        self.current.cancel()

    def cancel_all(self) -> None:
        """Vacía la cola y cancela la importación en curso."""
        self.waiting.clear()
        self.cancel_current()
        self.changed.emit()

    def _advance(self) -> None:
        """Arranca la próxima obra si la anterior ya terminó por completo (o falló o se canceló)."""
        if self.current is not None and self.current.is_active:
            return
        self._forget_current()
        while self.waiting and self.current is None:
            request = self.waiting.pop(0)
            start_import = self._start_import()
            session = start_import(request) if start_import is not None else None
            if session is None:
                logger.error("No se pudo empezar la importación de %s: sigue la próxima", request.source)
                continue
            self.current, self.current_request = session, request
            session.changed.connect(self._on_session_changed)
        self.changed.emit()

    def _forget_current(self) -> None:
        if self.current is not None:
            self.current.changed.disconnect(self._on_session_changed)
        self.current, self.current_request = None, None

    def _on_session_changed(self) -> None:
        """Se mira recién cuando vuelve el control al ciclo de eventos: la ventana encola el pipeline en el mismo
        aviso que cierra el fetch, y la sesión no está terminada hasta que lo hizo."""
        QTimer.singleShot(0, self._advance)
