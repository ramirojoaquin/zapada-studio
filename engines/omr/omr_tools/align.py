"""Alineación de la interpretación con la partitura (OMR) por DTW sobre eventos de ataque.

Los eventos son ataques agrupados (acordes) con su perfil de clases de altura (croma). La DTW es de
subsecuencia: la partitura se recorre entera, pero la interpretación puede tener material antes y
después (intro, otra obra al final). Memoria O(eventos de partitura x eventos de interpretación) en
bytes (solo punteros de retroceso); el costo se calcula fila por fila.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ONSET_GROUP_SECONDS = 0.05
HORIZONTAL_PENALTY = 0.1  # interpretación sin evento de partitura (adornos, notas que el OMR perdió)
VERTICAL_PENALTY = 0.4  # partitura sin evento interpretado; más cara que la horizontal porque con fin libre
# dejar los últimos eventos sin tocar compite con saltar el material extra del final (ver collapsed_measures)
SKIP_COST_CAP = 0.5  # un evento de un solo lado cuesta como mucho esto más la penalidad, no un desacierto entero
GOOD_MATCH_COST = 0.45  # costo máximo de un par diagonal para usarlo como ancla del mapa
OUTLIER_NEIGHBOURS = 3  # anclas a cada lado para predecir una por interpolación
OUTLIER_MIN_SECONDS = 0.25  # tolerancia mínima; si no, una negra al tempo local
COLLAPSE_RATIO = 0.25  # un compás más rápido que esta fracción del tempo mediano de la obra está colapsado
COLLAPSE_PASSES = 3  # soltar anclas puede dejar otro compás colapsado al lado

STEP_DIAGONAL, STEP_VERTICAL, STEP_HORIZONTAL = 0, 1, 2


@dataclass(frozen=True)
class OnsetEvent:
    position: float  # segundos (interpretación) o negras (partitura)
    pitches: tuple[int, ...]


@dataclass(frozen=True)
class Alignment:
    anchors_score: list[float]  # negras de la partitura
    anchors_time: list[float]  # segundos de la interpretación, crecientes
    path_cost: float  # costo medio por paso del camino
    matched_events: int  # eventos de partitura con un ancla buena
    score_events: int
    performance_events: int
    released_measures: list[int]  # índices de compases colapsados cuyas anclas se soltaron


def group_onsets(onsets: list[tuple[float, int]], window: float) -> list[OnsetEvent]:
    """Agrupa ataques (posición, altura) que caen a menos de `window` del primero del grupo."""
    events: list[OnsetEvent] = []
    group: list[int] = []
    group_start = None
    for position, pitch in sorted(onsets):
        if group_start is not None and position - group_start >= window:
            events.append(OnsetEvent(group_start, tuple(sorted(set(group)))))
            group = []
            group_start = None
        if group_start is None:
            group_start = position
        group.append(pitch)
    if group_start is not None:
        events.append(OnsetEvent(group_start, tuple(sorted(set(group)))))
    return events


def chroma_features(events: list[OnsetEvent]) -> np.ndarray:
    """Croma normalizado por evento (filas de norma 1)."""
    features = np.zeros((len(events), 12), dtype=np.float32)
    for row, event in enumerate(events):
        for pitch in event.pitches:
            features[row, pitch % 12] += 1.0
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError("Hay un evento de ataque sin alturas")
    return features / norms


def subsequence_dtw(score_features: np.ndarray, performance_features: np.ndarray,
                    horizontal_penalty: float = HORIZONTAL_PENALTY,
                    vertical_penalty: float = VERTICAL_PENALTY) -> tuple[list[tuple[int, int]], np.ndarray]:
    """DTW de subsecuencia: filas = partitura (se recorre entera), columnas = interpretación (inicio y fin libres).

    Devuelve el camino [(fila, columna)] y el costo local de cada par del camino. Cada fila se resuelve
    vectorizada: el paso horizontal se acumula con una suma acumulada y un mínimo acumulado.
    """
    rows, columns = len(score_features), len(performance_features)
    if rows < 2 or columns < 2:
        raise ValueError("Se necesitan al menos 2 eventos de cada lado para alinear")
    steps = np.empty((rows, columns), dtype=np.uint8)
    previous = (1.0 - performance_features @ score_features[0]).astype(np.float64)
    steps[0, :] = STEP_DIAGONAL  # inicio libre: el camino puede arrancar en cualquier columna
    for row in range(1, rows):
        local = 1.0 - performance_features @ score_features[row]
        from_diagonal = np.full(columns, np.inf, dtype=np.float64)
        from_diagonal[1:] = previous[:-1]
        skip = np.minimum(local, SKIP_COST_CAP)
        from_vertical = previous + vertical_penalty + skip
        from_diagonal = from_diagonal + local
        is_vertical = from_vertical < from_diagonal
        entry = np.where(is_vertical, from_vertical, from_diagonal)
        horizontal_cost = np.cumsum(skip + horizontal_penalty)
        best = horizontal_cost + np.minimum.accumulate(entry - horizontal_cost)
        is_horizontal = best < entry - 1e-9
        steps[row] = np.where(is_horizontal, STEP_HORIZONTAL, np.where(is_vertical, STEP_VERTICAL, STEP_DIAGONAL))
        previous = np.minimum(best, entry)
    column = int(np.argmin(previous))  # fin libre
    path = [(rows - 1, column)]
    row = rows - 1
    while row > 0:
        step = steps[row, column]
        if step == STEP_HORIZONTAL:
            column -= 1
        elif step == STEP_VERTICAL:
            row -= 1
        else:
            row -= 1
            column -= 1
        if column < 0:
            raise RuntimeError("La DTW se salió de la matriz al retroceder")
        path.append((row, column))
    path.reverse()
    pair_costs = np.array([1.0 - float(performance_features[c] @ score_features[r]) for r, c in path])
    return path, pair_costs


def isotonic_increasing(values: np.ndarray) -> np.ndarray:
    """Regresión isotónica (no decreciente) por promedio de vecinos que violan el orden."""
    blocks: list[list[float]] = []  # [suma, cantidad]
    for value in values:
        blocks.append([float(value), 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            total, count = blocks.pop()
            blocks[-1][0] += total
            blocks[-1][1] += count
    result = []
    for total, count in blocks:
        result.extend([total / count] * int(count))
    return np.array(result)


def outlier_mask(score_values: np.ndarray, times: np.ndarray) -> np.ndarray:
    """Marca anclas que se alejan más de una negra (al tempo local) de la recta entre sus vecinas."""
    count = len(times)
    mask = np.zeros(count, dtype=bool)
    span = OUTLIER_NEIGHBOURS
    for index in range(span, count - span):
        left, right = index - span, index + span
        score_step = score_values[right] - score_values[left]
        if score_step <= 0:
            continue
        rate = (times[right] - times[left]) / score_step
        predicted = times[left] + (score_values[index] - score_values[left]) * rate
        mask[index] = abs(times[index] - predicted) > max(OUTLIER_MIN_SECONDS, rate)
    return mask


def anchors_from_path(path: list[tuple[int, int]], pair_costs: np.ndarray, score_positions: list[float],
                      performance_times: list[float]) -> tuple[list[float], list[float]]:
    """Anclas (negra, segundo): por evento de partitura, el primer ataque con el que calza bien."""
    first_time: dict[int, float] = {}
    for index, (row, column) in enumerate(path):
        if pair_costs[index] <= GOOD_MATCH_COST and row not in first_time:
            first_time[row] = performance_times[column]
    rows = sorted(first_time)
    if len(rows) < 2:
        raise ValueError("La alineación no encontró suficientes coincidencias con la partitura")
    score_values = np.array([score_positions[row] for row in rows])
    times = np.array([first_time[row] for row in rows])
    keep = ~outlier_mask(score_values, times)
    score_values, times = score_values[keep], isotonic_increasing(times[keep])
    unique_score, unique_times = [], []
    for score_value, time in zip(score_values, times, strict=True):
        if unique_score and time <= unique_times[-1]:
            continue  # el mapa tiene que ser estrictamente creciente
        unique_score.append(float(score_value))
        unique_times.append(float(time))
    if len(unique_score) < 2:
        raise ValueError("La alineación no dejó anclas crecientes suficientes")
    return unique_score, unique_times


def collapsed_measures(boundaries: list[float], anchors_score: list[float], anchors_time: list[float]) -> list[int]:
    """Compases (índices) que el mapa toca a menos de COLLAPSE_RATIO del tempo mediano de la obra.

    El fin libre de la DTW puede amontonar los últimos compases en un instante (dejar eventos de la
    partitura sin tocar sale más barato que saltar el material extra de la interpretación).
    """
    edges = np.asarray(boundaries, dtype=np.float64)
    seconds_per_quarter = np.diff(map_score_to_time(edges, anchors_score, anchors_time)) / np.diff(edges)
    reference = float(np.median(seconds_per_quarter))
    return [int(index) for index in np.flatnonzero(seconds_per_quarter < COLLAPSE_RATIO * reference)]


def release_collapsed_measures(boundaries: list[float], anchors_score: list[float],
                               anchors_time: list[float]) -> tuple[list[float], list[float], list[int]]:
    """Suelta las anclas de los compases colapsados: quedan interpolados entre las anclas vecinas o, en
    los bordes, extrapolados al tempo de las anclas cercanas."""
    score_values, times = list(anchors_score), list(anchors_time)
    released: set[int] = set()
    for _ in range(COLLAPSE_PASSES):
        collapsed = [index for index in collapsed_measures(boundaries, score_values, times) if index not in released]
        if not collapsed:
            break
        released.update(collapsed)
        ranges = [(boundaries[index], boundaries[index + 1]) for index in collapsed]
        kept = [(value, time) for value, time in zip(score_values, times, strict=True)
                if not any(start <= value < end for start, end in ranges)]
        if len(kept) < 2:
            raise ValueError("La alineación quedó colapsada en casi toda la partitura")
        score_values, times = [value for value, _ in kept], [time for _, time in kept]
    return score_values, times, sorted(released)


def align_performance(score_events: list[OnsetEvent], performance_events: list[OnsetEvent],
                      measure_boundaries: list[float] | None = None) -> Alignment:
    """Alinea y devuelve las anclas del mapa. Con los inicios de compás (en negras, más el final del
    último) además suelta los compases colapsados."""
    path, pair_costs = subsequence_dtw(chroma_features(score_events), chroma_features(performance_events))
    anchors_score, anchors_time = anchors_from_path(
        path, pair_costs, [event.position for event in score_events], [event.position for event in performance_events]
    )
    released: list[int] = []
    if measure_boundaries is not None:
        anchors_score, anchors_time, released = release_collapsed_measures(measure_boundaries, anchors_score,
                                                                           anchors_time)
    return Alignment(anchors_score, anchors_time, float(np.mean(pair_costs)), len(anchors_score),
                     len(score_events), len(performance_events), released)


def map_score_to_time(positions: list[float] | np.ndarray, anchors_score: list[float],
                      anchors_time: list[float]) -> np.ndarray:
    """Negras a segundos por interpolación lineal entre anclas; fuera de ellas, con el tempo del borde."""
    positions = np.asarray(positions, dtype=np.float64)
    score_values = np.asarray(anchors_score)
    times = np.asarray(anchors_time)
    result = np.interp(positions, score_values, times)
    edge = min(len(score_values) - 1, 8)
    head_rate = (times[edge] - times[0]) / (score_values[edge] - score_values[0])
    tail_rate = (times[-1] - times[-1 - edge]) / (score_values[-1] - score_values[-1 - edge])
    before = positions < score_values[0]
    after = positions > score_values[-1]
    result[before] = times[0] - (score_values[0] - positions[before]) * head_rate
    result[after] = times[-1] + (positions[after] - score_values[-1]) * tail_rate
    return result
