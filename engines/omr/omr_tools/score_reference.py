"""Partitura de referencia (MusicXML del OMR): eventos de ataque en negras y compases con su métrica.

El OMR puede perder compases (saltos en la numeración) y equivocar la métrica. Los compases que
faltan se reponen como compases vacíos del largo del anterior, así la línea de tiempo de la
partitura deja lugar al material que la interpretación sí toca.
"""
from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from omr_tools.align import OnsetEvent, group_onsets

METER_TOLERANCE = 0.25  # negras: el contenido real del compás coincide con la métrica escrita
METER_WINDOW = 3  # compases a cada lado para la métrica más común cuando la escrita no calza
SCORE_ONSET_GROUP = 1e-6  # en la partitura los acordes caen en la misma posición exacta


@dataclass(frozen=True)
class ReferenceMeasure:
    number: int
    offset: float  # negras desde el inicio, contando los compases repuestos
    length: float  # negras que ocupa en la partitura
    numerator: int  # negras del compás para el borrador
    is_placeholder: bool  # compás que el OMR perdió


@dataclass(frozen=True)
class ScoreReference:
    events: list[OnsetEvent]  # posiciones en negras sobre la línea de tiempo con compases repuestos
    measures: list[ReferenceMeasure]

    def measure_boundaries(self) -> list[float]:
        """Inicio de cada compás en negras, más el final del último."""
        return [measure.offset for measure in self.measures] + [self.measures[-1].offset + self.measures[-1].length]


def infer_numerators(declared: list[float | None], lengths: list[float]) -> list[int]:
    """Negras por compás: la métrica escrita si calza con el contenido; si no, la más común alrededor.

    Un primer compás más corto que su métrica es una anacrusa y conserva su largo.
    """
    rounded = [max(1, round(length)) for length in lengths]
    numerators = []
    for index, (written, length) in enumerate(zip(declared, lengths, strict=True)):
        if written is not None and abs(length - written) <= METER_TOLERANCE:
            numerators.append(max(1, round(written)))
        elif index == 0 and written is not None and length < written:
            numerators.append(rounded[0])
        else:
            window = rounded[max(0, index - METER_WINDOW):index + METER_WINDOW + 1]
            counts = Counter(window)
            best = max(counts.values())
            candidates = [value for value, count in counts.items() if count == best]
            numerators.append(min(candidates, key=lambda value: (abs(value - length), value)))
    return numerators


def fill_missing_measures(numbers: list[int], offsets: list[float], lengths: list[float],
                          numerators: list[int]) -> tuple[list[ReferenceMeasure], list[float]]:
    """Repone los compases que faltan según la numeración. Devuelve los compases y, por cada compás
    original, cuántas negras se corre su posición en la línea de tiempo nueva."""
    measures: list[ReferenceMeasure] = []
    shifts: list[float] = []
    shift = 0.0
    for index, (number, offset, length, numerator) in enumerate(zip(numbers, offsets, lengths, numerators, strict=True)):
        if index > 0 and number > numbers[index - 1] + 1:
            previous = measures[-1]
            for missing in range(numbers[index - 1] + 1, number):
                measures.append(ReferenceMeasure(missing, offset + shift, float(previous.numerator),
                                                 previous.numerator, True))
                shift += previous.numerator
        shifts.append(shift)
        measures.append(ReferenceMeasure(number, offset + shift, length, numerator, False))
    return measures, shifts


def load_reference(musicxml_path: Path) -> ScoreReference:
    """Lee el MusicXML con music21: ataques (sin notas de adorno ni continuaciones de ligadura) y compases."""
    from music21 import converter, meter

    score = converter.parse(str(musicxml_path))
    if not score.parts:
        raise ValueError(f"{musicxml_path} no tiene pentagramas")
    first_part_measures = list(score.parts[0].getElementsByClass("Measure"))
    if len(first_part_measures) < 2:
        raise ValueError(f"{musicxml_path} tiene menos de 2 compases")
    numbers = [measure.number for measure in first_part_measures]
    if any(later <= earlier for earlier, later in itertools.pairwise(numbers)):
        raise ValueError(f"La numeración de compases de {musicxml_path} no es creciente: no se puede alinear")
    offsets = [float(measure.offset) for measure in first_part_measures]
    lengths = [later - earlier for earlier, later in itertools.pairwise(offsets)]
    lengths.append(max(float(part.getElementsByClass("Measure")[-1].duration.quarterLength) for part in score.parts))
    declared = []
    for measure in first_part_measures:
        signature = measure.timeSignature or measure.getContextByClass(meter.TimeSignature)
        declared.append(float(signature.barDuration.quarterLength) if signature else None)
    measures, shifts = fill_missing_measures(numbers, offsets, lengths, infer_numerators(declared, lengths))
    shift_by_number = dict(zip(numbers, shifts, strict=True))

    onsets: list[tuple[float, int]] = []
    for part in score.parts:
        for measure in part.getElementsByClass("Measure"):
            base = float(measure.offset) + shift_by_number.get(measure.number, 0.0)
            for element in measure.recurse().notes:
                if element.duration.quarterLength == 0:
                    continue
                position = base + float(element.getOffsetInHierarchy(measure))
                for single in element.notes if element.isChord else [element]:
                    if single.tie is not None and single.tie.type in ("stop", "continue"):
                        continue
                    onsets.append((position, single.pitch.midi))
    if not onsets:
        raise ValueError(f"{musicxml_path} no tiene notas")
    return ScoreReference(group_onsets(onsets, SCORE_ONSET_GROUP), measures)
