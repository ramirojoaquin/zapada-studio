"""Mapa de tempo del borrador: pulsos (segundos) y compases, desde la alineación con la partitura,
los tiempos fuertes marcados en la app o el seguimiento de pulsos, en ese orden de prioridad."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import numpy as np

from omr_tools.align import Alignment, map_score_to_time
from omr_tools.grid import beat_position, fit_beats_to_notes, measure_lengths, measure_starts
from omr_tools.score_reference import ScoreReference

SOURCE_ALIGNMENT = "alignment"
SOURCE_ALIGNMENT_DOWNBEATS = "alignment+downbeats"
SOURCE_DOWNBEATS = "downbeats"
SOURCE_BEAT_TRACKER = "beat_this"
SOURCE_FIXED = "fixed"

TAP_MATCH_RATIO = 0.5  # un tiempo fuerte marcado corrige el compás alineado más cercano si está a menos de medio compás
CORRECTION_REACH_MEASURES = 2  # la corrección de un tiempo fuerte se apaga en este número de compases
INNER_BEAT_MARGIN = 0.3  # fracción del pulso: un pulso detectado tan cerca del borde del compás no cuenta como interno
SPAN_TOLERANCE_SECONDS = 0.1  # notas que arrancan apenas antes del primer compás se conservan


@dataclass
class TempoMap:
    source: str
    beats: list[float]  # segundos; incluye el final del último compás
    measures: list[tuple[int, int]]  # (pulso de inicio, pulsos del compás), como espera build_score
    numbers: list[int]
    span: tuple[float, float] | None  # tramo cubierto; las notas de afuera quedan fuera del borrador
    details: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "version": 1,
            "source": self.source,
            "span": list(self.span) if self.span else None,
            "beats": [round(value, 4) for value in self.beats],
            "measures": [
                {"number": number, "time": round(self.beats[start], 4), "start_beat": start, "beats": length}
                for number, (start, length) in zip(self.numbers, self.measures)
            ],
            **self.details,
        }


def save_tempo_map(tempo_map: TempoMap, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(tempo_map.to_json(), ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def read_downbeats(markers_path: Path) -> list[float]:
    """Tiempos fuertes marcados en la app (`downbeats` de markers.json), ordenados; vacío si no hay."""
    if not markers_path.is_file():
        return []
    document = json.loads(markers_path.read_text(encoding="utf-8"))
    entries = document.get("downbeats") or []
    if not isinstance(entries, list):
        raise ValueError(f"{markers_path}: 'downbeats' tiene que ser una lista")
    times = sorted({float(entry["time"]) for entry in entries})
    return times


def _grid_from_boundaries(boundaries: list[float], numerators: list[int],
                          inner_beats: list[list[float] | None]) -> tuple[list[float], list[tuple[int, int]]]:
    """Pulsos y compases desde los inicios de compás (más el final del último) y los pulsos internos."""
    beats: list[float] = []
    measures: list[tuple[int, int]] = []
    for index, numerator in enumerate(numerators):
        start, end = boundaries[index], boundaries[index + 1]
        inner = inner_beats[index]
        if inner is None or len(inner) != numerator - 1:
            inner = [start + (end - start) * step / numerator for step in range(1, numerator)]
        measures.append((len(beats), numerator))
        beats.append(start)
        beats.extend(inner)
    beats.append(boundaries[-1])
    return beats, measures


def assign_taps_to_measures(taps: list[float], measure_times: np.ndarray) -> tuple[dict[int, float], list[float]]:
    """Cada tiempo fuerte marcado va al compás alineado más cercano (a menos de medio compás).
    Devuelve {compás: tiempo} y los tiempos que no calzaron con ninguno."""
    durations = np.diff(measure_times)
    assigned: dict[int, float] = {}
    ignored: list[float] = []
    for tap in taps:
        index = int(np.argmin(np.abs(measure_times[:-1] - tap)))
        if abs(measure_times[index] - tap) > TAP_MATCH_RATIO * durations[index]:
            ignored.append(tap)
            continue
        if index in assigned and abs(assigned[index] - measure_times[index]) <= abs(tap - measure_times[index]):
            ignored.append(tap)
            continue
        if index in assigned:
            ignored.append(assigned[index])
        assigned[index] = tap
    return assigned, sorted(ignored)


def local_correction(beat_count: int, anchors: dict[int, float], reach: dict[int, int]) -> np.ndarray:
    """Corrección por pulso: exacta en cada pulso anclado, lineal entre anclas vecinas y apagándose
    en `reach` pulsos cuando la vecina está más lejos."""
    correction = np.zeros(beat_count)
    positions = sorted(anchors)
    for beat in range(beat_count):
        previous = [position for position in positions if position <= beat]
        following = [position for position in positions if position >= beat]
        left = previous[-1] if previous else None
        right = following[0] if following else None
        if left is not None and left == right:
            correction[beat] = anchors[left]
            continue
        if left is not None and right is not None and right - left <= reach[left] + reach[right]:
            weight = (beat - left) / (right - left)
            correction[beat] = anchors[left] * (1 - weight) + anchors[right] * weight
            continue
        if left is not None:
            correction[beat] += anchors[left] * max(0.0, 1 - (beat - left) / reach[left])
        if right is not None:
            correction[beat] += anchors[right] * max(0.0, 1 - (right - beat) / reach[right])
    return correction


def tempo_map_from_alignment(reference: ScoreReference, alignment: Alignment, taps: list[float]) -> TempoMap:
    """Compases y métricas del OMR; cada pulso es una fracción pareja del compás en negras, llevada a
    segundos por el mapa de la alineación. Los tiempos fuertes marcados lo corrigen localmente."""
    positions: list[float] = []
    measures: list[tuple[int, int]] = []
    for measure in reference.measures:
        measures.append((len(positions), measure.numerator))
        positions.extend(measure.offset + measure.length * step / measure.numerator for step in range(measure.numerator))
    last = reference.measures[-1]
    positions.append(last.offset + last.length)
    times = map_score_to_time(positions, alignment.anchors_score, alignment.anchors_time)
    warnings: list[str] = []
    if alignment.released_measures:
        numbers = [reference.measures[index].number for index in alignment.released_measures]
        warnings.append(f"La alineación amontonaba {len(numbers)} compases (entre el {numbers[0]} y el {numbers[-1]}): "
                        "se soltaron sus anclas y se reparten al tempo de los compases vecinos")
    source = SOURCE_ALIGNMENT
    used_taps = 0
    if len(taps) >= 2:
        start_beats = [start for start, _ in measures] + [len(positions) - 1]
        assigned, ignored = assign_taps_to_measures(taps, times[start_beats])
        if ignored:
            warnings.append(f"{len(ignored)} tiempos fuertes marcados no calzan con ningún compás alineado y no se usan "
                            f"(entre {ignored[0]:.2f} y {ignored[-1]:.2f} s)")
        if assigned:
            anchors = {measures[index][0]: tap - times[measures[index][0]] for index, tap in assigned.items()}
            reach = {measures[index][0]: CORRECTION_REACH_MEASURES * measures[index][1] for index in assigned}
            times = times + local_correction(len(times), anchors, reach)
            source = SOURCE_ALIGNMENT_DOWNBEATS
            used_taps = len(assigned)
    if np.any(np.diff(times) <= 0):
        raise ValueError("El mapa de tempo quedó no creciente: revisar los tiempos fuertes marcados")
    beats = [float(value) for value in times]
    details = {
        "alignment": {
            "reference": "score/omr.musicxml",
            "score_events": alignment.score_events,
            "performance_events": alignment.performance_events,
            "matched_events": alignment.matched_events,
            "path_cost": round(alignment.path_cost, 4),
            "released_measures": [reference.measures[index].number for index in alignment.released_measures],
        },
        "downbeats_used": used_taps,
        "placeholder_measures": [measure.number for measure in reference.measures if measure.is_placeholder],
    }
    return TempoMap(source, beats, measures, [measure.number for measure in reference.measures],
                    (beats[0], beats[-1]), details, warnings)


def tempo_map_from_downbeats(taps: list[float], tracked_beats: list[float], tracked_downbeats: list[float]) -> TempoMap:
    """Los tiempos fuertes marcados son inicios de compás exactos (el primero es el compás 1). Los pulsos
    internos salen del seguimiento; después del último marcado sigue con los tiempos fuertes detectados."""
    if len(taps) < 2:
        raise ValueError("Se necesitan al menos 2 tiempos fuertes marcados")
    if len(tracked_beats) < 2:
        raise ValueError("Se necesitan pulsos detectados para repartir los pulsos de cada compás")
    tracked = np.asarray(tracked_beats)
    global_period = float(np.median(np.diff(tracked)))
    last_tap_period = taps[-1] - taps[-2]
    continuation = [value for value in tracked_downbeats if value > taps[-1] + 0.5 * last_tap_period]
    starts = list(taps) + continuation
    final_end = starts[-1] + (starts[-1] - starts[-2])
    boundaries = starts + [final_end]
    numerators: list[int] = []
    inner_beats: list[list[float] | None] = []
    for start, end in zip(boundaries, boundaries[1:]):
        inside = tracked[(tracked >= start) & (tracked <= end)]
        period = float(np.median(np.diff(inside))) if len(inside) >= 3 else global_period
        numerator = max(1, round((end - start) / period))
        margin = INNER_BEAT_MARGIN * period
        inner = tracked[(tracked > start + margin) & (tracked < end - margin)]
        numerators.append(numerator)
        inner_beats.append([float(value) for value in inner])
    numerators[-1] = numerators[-2]
    inner_beats[-1] = None
    beats, measures = _grid_from_boundaries(boundaries, numerators, inner_beats)
    details = {"alignment": None, "downbeats_used": len(taps), "tracked_measures_after_downbeats": len(continuation)}
    return TempoMap(SOURCE_DOWNBEATS, beats, measures, list(range(1, len(measures) + 1)), (taps[0], final_end), details)


def tempo_map_from_beat_tracker(notes: list[dict], beats: list[float], downbeats: list[float], source: str) -> TempoMap:
    """Camino anterior: pulsos y tiempos fuertes detectados, extendidos para cubrir todas las notas."""
    fitted = fit_beats_to_notes(notes, beats)
    starts = measure_starts(fitted, downbeats)
    last_beat = int(np.ceil(max(beat_position(note["end"], fitted) for note in notes)))
    measures = measure_lengths([start for start in starts if start < last_beat], last_beat)
    details = {"alignment": None, "downbeats_used": 0, "typical_measure_beats": int(median(length for _, length in measures))}
    return TempoMap(source, fitted, measures, list(range(1, len(measures) + 1)), None, details)


def filter_notes_to_span(notes: list[dict], span: tuple[float, float] | None) -> tuple[list[dict], list[str]]:
    """Deja las notas cuyo ataque cae dentro del tramo; avisa el rango de tiempo de lo que queda afuera."""
    if span is None:
        return notes, []
    start, end = span
    inside = [note for note in notes if start - SPAN_TOLERANCE_SECONDS <= note["start"] < end]
    before = [note for note in notes if note["start"] < start - SPAN_TOLERANCE_SECONDS]
    after = [note for note in notes if note["start"] >= end]
    warnings = []
    if before:
        warnings.append(f"{len(before)} notas antes del primer compás quedan fuera del borrador "
                        f"({before[0]['start']:.2f} a {before[-1]['start']:.2f} s)")
    if after:
        warnings.append(f"{len(after)} notas después del último compás quedan fuera del borrador "
                        f"({after[0]['start']:.2f} a {after[-1]['start']:.2f} s)")
    return inside, warnings
