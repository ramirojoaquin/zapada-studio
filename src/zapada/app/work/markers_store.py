"""Marcadores y loops de una obra: lectura, escritura atómica y recarga ante cambios externos (docs/formats.md)."""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from zapada.errors import CodedError

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
RELOAD_DELAY_MS = 120
LOOP_MATCH_SECONDS = 0.001


class MarkersError(CodedError):
    """El archivo de marcadores no se pudo leer o escribir."""


@dataclass
class Marker:
    id: str
    time: float
    label: str = ""


@dataclass
class SavedLoop:
    id: str
    start: float
    end: float
    label: str = ""
    tolerance_ms: int | None = None  # tolerancia del modo espera en este loop; None usa la de por omisión


@dataclass
class Downbeat:
    id: str
    time: float


@dataclass
class MarkersData:
    markers: list[Marker] = field(default_factory=list)
    loops: list[SavedLoop] = field(default_factory=list)
    downbeats: list[Downbeat] = field(default_factory=list)


def build_identifier(prefix: str, taken: set[str]) -> str:
    """Id con la forma m-<milisegundos>; si ya existe suma un milisegundo."""
    stamp = int(time.time() * 1000)
    while f"{prefix}-{stamp}" in taken:
        stamp += 1
    return f"{prefix}-{stamp}"


def _identifier_stamp(identifier: str) -> int:
    suffix = identifier.rsplit("-", 1)[-1]
    return int(suffix) if suffix.isdigit() else 0


def parse_markers_document(document: dict) -> MarkersData:
    if document.get("version") != FORMAT_VERSION:
        raise MarkersError("markers-version-unsupported", version=str(document.get("version")))
    markers = [
        Marker(id=str(entry["id"]), time=float(entry["time"]), label=str(entry.get("label", "")))
        for entry in document.get("markers", [])
    ]
    loops = [
        SavedLoop(id=str(entry["id"]), start=float(entry["start"]), end=float(entry["end"]),
                  label=str(entry.get("label", "")),
                  tolerance_ms=int(entry["tolerance_ms"]) if entry.get("tolerance_ms") is not None else None)
        for entry in document.get("loops", [])
    ]
    downbeats = [Downbeat(id=str(entry["id"]), time=float(entry["time"])) for entry in document.get("downbeats", [])]
    markers.sort(key=lambda marker: marker.time)
    downbeats.sort(key=lambda downbeat: downbeat.time)
    return MarkersData(markers=markers, loops=loops, downbeats=downbeats)


def build_markers_document(data: MarkersData) -> dict:
    return {
        "version": FORMAT_VERSION,
        "updated": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "markers": [
            {"id": marker.id, "time": round(marker.time, 3), "label": marker.label}
            for marker in sorted(data.markers, key=lambda marker: marker.time)
        ],
        "loops": [
            {"id": loop.id, "start": round(loop.start, 3), "end": round(loop.end, 3), "label": loop.label,
             **({"tolerance_ms": loop.tolerance_ms} if loop.tolerance_ms is not None else {})}
            for loop in data.loops
        ],
        "downbeats": [
            {"id": downbeat.id, "time": round(downbeat.time, 3)}
            for downbeat in sorted(data.downbeats, key=lambda downbeat: downbeat.time)
        ],
    }


def read_markers_file(path: Path) -> MarkersData:
    """Lee markers.json; un archivo que no existe es una lista vacía."""
    if not path.is_file():
        return MarkersData()
    try:
        return parse_markers_document(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise MarkersError("markers-unreadable", str(error), path=str(path)) from error


def write_markers_file(path: Path, data: MarkersData) -> None:
    """Escritura atómica: archivo temporal en la misma carpeta y rename."""
    document = build_markers_document(data)
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        raise MarkersError("markers-unsaveable", str(error), path=str(path)) from error


class MarkersDocument(QObject):
    """Estado de marcadores y loops con persistencia y vigilancia del archivo."""

    changed = Signal()
    error_occurred = Signal(object)

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self.data = MarkersData()
        self._last_signature: tuple[int, int] | None = None
        self._watcher = QFileSystemWatcher(self)
        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(RELOAD_DELAY_MS)
        self._reload_timer.timeout.connect(self.reload_if_modified)
        self._watcher.fileChanged.connect(self._schedule_reload)
        self._watcher.directoryChanged.connect(self._schedule_reload)
        self.reload_if_modified()
        self._refresh_watches()

    def _signature(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def _refresh_watches(self) -> None:
        """Un rename atómico reemplaza el inodo y Qt deja de vigilar el archivo: se vuelve a agregar."""
        directory = str(self.path.parent)
        if self.path.parent.is_dir() and directory not in self._watcher.directories():
            self._watcher.addPath(directory)
        if self.path.is_file() and str(self.path) not in self._watcher.files():
            self._watcher.addPath(str(self.path))

    def _schedule_reload(self, _path: str) -> None:
        self._reload_timer.start()

    def reload_if_modified(self) -> bool:
        """Recarga si el archivo cambió desde la última lectura o escritura propia."""
        self._refresh_watches()
        signature = self._signature()
        if signature == self._last_signature:
            return False
        try:
            self.data = read_markers_file(self.path)
        except MarkersError as error:
            logger.error("Recarga de marcadores fallida: %s", error)
            self.error_occurred.emit(error.info)
            self._last_signature = signature
            return False
        self._last_signature = signature
        self.changed.emit()
        return True

    def save(self) -> None:
        try:
            write_markers_file(self.path, self.data)
        except MarkersError as error:
            logger.error("%s", error)
            self.error_occurred.emit(error.info)
            return
        self._last_signature = self._signature()
        self._refresh_watches()
        self.changed.emit()

    def add_marker(self, at_seconds: float, label: str = "") -> Marker:
        taken = {marker.id for marker in self.data.markers}
        marker = Marker(id=build_identifier("m", taken), time=max(0.0, at_seconds), label=label)
        self.data.markers.append(marker)
        self.data.markers.sort(key=lambda entry: entry.time)
        self.save()
        return marker

    def rename_marker(self, marker_id: str, label: str) -> None:
        for marker in self.data.markers:
            if marker.id == marker_id:
                marker.label = label
                self.save()
                return

    def delete_marker(self, marker_id: str) -> None:
        self.data.markers = [marker for marker in self.data.markers if marker.id != marker_id]
        self.save()

    def add_loop(self, start: float, end: float, label: str = "") -> SavedLoop:
        taken = {loop.id for loop in self.data.loops}
        loop = SavedLoop(id=build_identifier("l", taken), start=min(start, end), end=max(start, end), label=label)
        self.data.loops.append(loop)
        self.save()
        return loop

    def rename_loop(self, loop_id: str, label: str) -> None:
        for loop in self.data.loops:
            if loop.id == loop_id:
                loop.label = label
                self.save()
                return

    def find_loop(self, start: float, end: float) -> SavedLoop | None:
        """El loop guardado que coincide con el tramo A-B dado (dentro de 1 ms)."""
        for loop in self.data.loops:
            if abs(loop.start - start) <= LOOP_MATCH_SECONDS and abs(loop.end - end) <= LOOP_MATCH_SECONDS:
                return loop
        return None

    def set_loop_tolerance(self, loop_id: str, tolerance_ms: int | None) -> None:
        for loop in self.data.loops:
            if loop.id == loop_id and loop.tolerance_ms != tolerance_ms:
                loop.tolerance_ms = tolerance_ms
                self.save()
                return

    def delete_loop(self, loop_id: str) -> None:
        self.data.loops = [loop for loop in self.data.loops if loop.id != loop_id]
        self.save()

    def add_downbeat(self, at_seconds: float) -> Downbeat:
        """Primer tiempo de un compás tocado a mano; la lista queda ordenada por tiempo."""
        taken = {downbeat.id for downbeat in self.data.downbeats}
        downbeat = Downbeat(id=build_identifier("d", taken), time=max(0.0, at_seconds))
        self.data.downbeats.append(downbeat)
        self.data.downbeats.sort(key=lambda entry: entry.time)
        self.save()
        return downbeat

    def undo_downbeat(self) -> Downbeat | None:
        """Quita el último compás tocado (el de id más reciente, no el de tiempo mayor)."""
        if not self.data.downbeats:
            return None
        latest = max(self.data.downbeats, key=lambda downbeat: _identifier_stamp(downbeat.id))
        self.data.downbeats.remove(latest)
        self.save()
        return latest

    def clear_downbeats(self) -> None:
        if self.data.downbeats:
            self.data.downbeats = []
            self.save()

    def previous_marker_time(self, at_seconds: float) -> float | None:
        earlier = [marker.time for marker in self.data.markers if marker.time < at_seconds - 0.5]
        return earlier[-1] if earlier else None

    def next_marker_time(self, at_seconds: float) -> float | None:
        later = [marker.time for marker in self.data.markers if marker.time > at_seconds + 0.05]
        return later[0] if later else None
