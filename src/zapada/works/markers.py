"""Marcadores, loops y tiempos fuertes de una obra (`markers.json`): lectura y escritura atómica (docs/formats.md)."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1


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


def identifier_stamp(identifier: str) -> int:
    suffix = identifier.rsplit("-", 1)[-1]
    return int(suffix) if suffix.isdigit() else 0


def parse_markers_document(document: object) -> MarkersData:
    """markers.json from its parsed JSON; raises TypeError, KeyError or ValueError on an unexpected shape."""
    if not isinstance(document, dict):
        raise TypeError(f"markers.json is not an object: {type(document).__name__}")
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
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise MarkersError("markers-unreadable", str(error), path=str(path)) from error


def write_markers_file(path: Path, data: MarkersData) -> None:
    """Escritura atómica: archivo temporal en la misma carpeta y rename."""
    try:
        write_json_atomically(path, build_markers_document(data))
    except OSError as error:
        raise MarkersError("markers-unsaveable", str(error), path=str(path)) from error


def read_downbeats(path: Path | None) -> list[float]:
    """Los tiempos fuertes (segundos) marcados en `markers.json`; vacío si no hay archivo o no se puede leer (se
    registra)."""
    if path is None:
        return []
    try:
        return sorted(downbeat.time for downbeat in read_markers_file(Path(path)).downbeats)
    except CodedError as error:
        logger.warning("No se pudieron leer los tiempos fuertes de %s: %s", path, error)
        return []
