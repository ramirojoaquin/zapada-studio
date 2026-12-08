"""Sincronía de una partitura con la grabación (COMP-15): una tabla de anclas (compás, segundo del audio).

Cada ancla dice en qué segundo de la grabación empieza un compás de la partitura. Entre dos anclas el tiempo corre
lineal en negras, y fuera de ellas sigue la pendiente del tramo más cercano, así que el cursor interpola. La tabla se
arma sola con los pulsos detectados (`<fuente>.tempo.json` o los tiempos fuertes de `<fuente>.beats.json`), se corrige
con toques mientras suena o arrastrando un ancla, y guarda su historia para deshacer y rehacer. Sin Qt.
Formato del archivo en docs/formats.md ("score/<fuente>.sync.json").
"""
from __future__ import annotations

import json
import logging
import os
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from zapada.app.viewers.score.score_timing import QuarterClock, TempoGrid
from zapada.errors import CodedError

logger = logging.getLogger(__name__)

SYNC_VERSION = 1
ORIGIN_AUTO = "auto"
ORIGIN_MANUAL = "manual"
MIN_GAP_SECONDS = 0.05  # separación mínima entre anclas vecinas: el reloj tiene que seguir creciendo
HISTORY_LIMIT = 200


class ScoreSyncError(CodedError):
    """No se pudo leer o guardar la tabla de sincronía de la partitura."""


@dataclass(frozen=True)
class SyncAnchor:
    """El compás `measure` (índice desde 0 en el orden del mapa de tiempos de Verovio) empieza en `seconds`."""

    measure: int
    seconds: float
    origin: str = ORIGIN_MANUAL


@dataclass(frozen=True)
class SyncFile:
    measure_count: int
    anchors: tuple[SyncAnchor, ...]


def read_sync_file(path: Path) -> SyncFile:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        if document["version"] != SYNC_VERSION:
            raise ValueError(f"unsupported version {document['version']}")
        anchors = tuple(SyncAnchor(int(entry["measure"]), float(entry["seconds"]), str(entry["origin"]))
                        for entry in document["anchors"])
        return SyncFile(int(document["measure_count"]), anchors)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScoreSyncError("score-sync-unreadable", str(error), path=str(path)) from error


def write_sync_file(path: Path, measure_count: int, anchors: Iterable[SyncAnchor]) -> None:
    """Escribe en un archivo temporal vecino y lo mueve al nombre final: nunca queda uno a medias."""
    document = {"version": SYNC_VERSION, "measure_count": measure_count,
                "anchors": [{"measure": anchor.measure, "seconds": round(anchor.seconds, 4), "origin": anchor.origin}
                            for anchor in anchors]}
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        raise ScoreSyncError("score-sync-unsaveable", str(error), path=str(path)) from error


def read_downbeats(path: Path | None) -> list[float]:
    """Los tiempos fuertes (segundos) de `<fuente>.beats.json`; vacío si no hay archivo o no se puede leer (se registra)."""
    if path is None or not Path(path).is_file():
        return []
    try:
        return [float(value) for value in json.loads(Path(path).read_text(encoding="utf-8"))["downbeats"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        logger.warning("No se pudieron leer los tiempos fuertes de %s: %s", path, error)
        return []


def arm_from_grid(measure_count: int, grid: TempoGrid) -> tuple[SyncAnchor, ...]:
    """Una ancla por compás desde el mapa de tempo de la partitura; vacío si cuenta otros compases que la partitura."""
    if len(grid.measures) != measure_count:
        return ()
    return tuple(SyncAnchor(index, grid.beats[start_beat], ORIGIN_AUTO)
                 for index, (start_beat, _beats) in enumerate(grid.measures))


def arm_from_downbeats(measure_count: int, downbeats: Sequence[float]) -> tuple[SyncAnchor, ...]:
    """Una ancla por tiempo fuerte detectado, tomando el primero como el compás 1; los compases que quedan sin
    tiempo fuerte siguen la pendiente del último tramo. Los tiempos fuertes pegados (menos de MIN_GAP_SECONDS) se
    descartan."""
    anchors: list[SyncAnchor] = []
    for index, seconds in enumerate(downbeats[:measure_count]):
        if not anchors or seconds >= anchors[-1].seconds + MIN_GAP_SECONDS:
            anchors.append(SyncAnchor(index, float(seconds), ORIGIN_AUTO))
    return tuple(anchors)


def sync_clock(anchors: Sequence[SyncAnchor], measure_quarters: Sequence[float]) -> QuarterClock | None:
    """Reloj (negra, segundo) por las anclas; None con menos de 2 anclas válidas, o sea que sigue valiendo el tempo
    de siempre. Una ancla de un compás que la partitura no tiene se ignora."""
    points: list[tuple[float, float]] = []
    for anchor in sorted(anchors, key=lambda entry: entry.measure):
        if not 0 <= anchor.measure < len(measure_quarters):
            continue
        point = (float(measure_quarters[anchor.measure]), anchor.seconds)
        if not points or (point[0] > points[-1][0] and point[1] > points[-1][1]):
            points.append(point)
    if len(points) < 2:
        return None
    return QuarterClock([quarter for quarter, _seconds in points], [seconds for _quarter, seconds in points])


def measure_position(clock: QuarterClock, measure_quarters: Sequence[float], seconds: float) -> float:
    """Dónde cae un segundo de audio en la partitura, en compases: 3,5 es la mitad del compás de índice 3."""
    quarter = clock.quarter_at(seconds)
    index = min(max(bisect_right(measure_quarters, quarter) - 1, 0), len(measure_quarters) - 1)
    if index + 1 < len(measure_quarters):
        length = measure_quarters[index + 1] - measure_quarters[index]
    else:
        length = measure_quarters[index] - measure_quarters[index - 1] if index else 1.0
    return index + (quarter - measure_quarters[index]) / length


def drag_seconds(anchor_seconds: float, delta_x: float, measure_width: float, measure_seconds: float,
                 lower: float, upper: float) -> float:
    """El segundo al que lleva arrastrar un ancla `delta_x` en la partitura: el compás ocupa `measure_width` y dura
    `measure_seconds`, así que cada unidad horizontal vale `measure_seconds / measure_width`. El resultado no cruza a
    las anclas vecinas (`lower` y `upper`, a MIN_GAP_SECONDS de ellas)."""
    rate = measure_seconds / measure_width if measure_width > 0 else 0.0
    return min(max(anchor_seconds + delta_x * rate, lower + MIN_GAP_SECONDS), upper - MIN_GAP_SECONDS)


class SyncTable:
    """Las anclas de una partitura de `measure_count` compases, con deshacer y rehacer. Cada cambio devuelve si hizo
    algo; los que no cambian nada no entran en la historia."""

    def __init__(self, measure_count: int, anchors: Iterable[SyncAnchor] = ()) -> None:
        self.measure_count = measure_count
        self._anchors: dict[int, SyncAnchor] = {anchor.measure: anchor for anchor in anchors
                                                if 0 <= anchor.measure < measure_count}
        self._undo: list[tuple[SyncAnchor, ...]] = []
        self._redo: list[tuple[SyncAnchor, ...]] = []
        self._last_tapped = -1

    @property
    def anchors(self) -> tuple[SyncAnchor, ...]:
        return tuple(self._anchors[measure] for measure in sorted(self._anchors))

    def anchor_at(self, measure: int) -> SyncAnchor | None:
        return self._anchors.get(measure)

    def next_measure_to_tap(self) -> int:
        """El compás que sigue al último que se tocó; el primero si todavía no se tocó ninguno."""
        return min(self._last_tapped + 1, self.measure_count - 1)

    def tap(self, measure: int, seconds: float) -> bool:
        """Un toque: el compás empieza ahora. Las anclas que quedarían fuera de orden con ésta (las de compases
        posteriores que ya pasaron, las de anteriores que todavía no llegaron) se sacan: el toque manda."""
        if not 0 <= measure < self.measure_count or seconds < 0:
            return False
        kept = {index: anchor for index, anchor in self._anchors.items()
                if (index < measure and anchor.seconds <= seconds - MIN_GAP_SECONDS)
                or (index > measure and anchor.seconds >= seconds + MIN_GAP_SECONDS)}
        kept[measure] = SyncAnchor(measure, seconds, ORIGIN_MANUAL)
        self._last_tapped = measure
        return self._commit(kept)

    def move(self, measure: int, seconds: float) -> bool:
        """Arrastra un ancla a otro segundo. No cruza a sus vecinas: se queda a MIN_GAP_SECONDS de ellas."""
        anchor = self._anchors.get(measure)
        if anchor is None:
            return False
        lower, upper = self.neighbor_limits(measure)
        seconds = min(max(seconds, lower + MIN_GAP_SECONDS), upper - MIN_GAP_SECONDS)
        if seconds == anchor.seconds and anchor.origin == ORIGIN_MANUAL:
            return False
        moved = dict(self._anchors)
        moved[measure] = SyncAnchor(measure, seconds, ORIGIN_MANUAL)
        return self._commit(moved)

    def neighbor_limits(self, measure: int) -> tuple[float, float]:
        """Los segundos de las anclas vecinas (menos y más infinito si no hay)."""
        before = [anchor.seconds for index, anchor in self._anchors.items() if index < measure]
        after = [anchor.seconds for index, anchor in self._anchors.items() if index > measure]
        return (max(before) if before else float("-inf")), (min(after) if after else float("inf"))

    def remove(self, measure: int) -> bool:
        if measure not in self._anchors:
            return False
        return self._commit({index: anchor for index, anchor in self._anchors.items() if index != measure})

    def replace_all(self, anchors: Iterable[SyncAnchor]) -> bool:
        """Cambia toda la tabla (armarla desde los pulsos o vaciarla) como un solo paso de la historia."""
        return self._commit({anchor.measure: anchor for anchor in anchors if 0 <= anchor.measure < self.measure_count})

    def _commit(self, anchors: dict[int, SyncAnchor]) -> bool:
        if anchors == self._anchors:
            return False
        self._undo.append(self.anchors)
        del self._undo[:-HISTORY_LIMIT]
        self._redo.clear()
        self._anchors = anchors
        return True

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self.anchors)
        self._anchors = {anchor.measure: anchor for anchor in self._undo.pop()}
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self.anchors)
        self._anchors = {anchor.measure: anchor for anchor in self._redo.pop()}
        return True
