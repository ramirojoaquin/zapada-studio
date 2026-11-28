"""Compara cómo lee un MusicXML Verovio (la pauta de la app) y music21 (el piano roll y el sonido).

Las dos lecturas deben dar las mismas notas en los mismos compases y tiempos. Se compara, por compás, el
multiconjunto de (altura MIDI, inicio dentro del compás en negras); una nota ligada a la anterior no es un inicio
nuevo en ninguna de las dos lecturas. Uso: python -m omr_tools.reading_check <archivo.musicxml> [...]"""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import music21
import verovio

TICKS_PER_QUARTER = 120  # resolución de comparación: cubre tresillos, seisillos y fusas
TOLERANCE_TICKS = 2  # Verovio entrega el tiempo en coma flotante

REPEAT_SUFFIX = re.compile(r"-rend\d+$")  # Verovio repite los id de las notas de una sección repetida con este sufijo

NoteKey = tuple[int, int]  # (altura MIDI, inicio en ticks dentro del compás)


@dataclass
class MeasureDifference:
    measure: int
    only_verovio: list[NoteKey] = field(default_factory=list)
    only_music21: list[NoteKey] = field(default_factory=list)


@dataclass
class ReadingComparison:
    verovio_notes: int
    music21_notes: int
    verovio_measures: int
    music21_measures: int
    differences: list[MeasureDifference]

    @property
    def is_equal(self) -> bool:
        return not self.differences and self.verovio_measures == self.music21_measures


def _ticks(quarters: float) -> int:
    return round(float(quarters) * TICKS_PER_QUARTER)


def read_with_verovio(path: Path) -> tuple[dict[int, list[NoteKey]], int]:
    """Inicios de nota por compás (índice desde 1) según el mapa de tiempos de Verovio (que cuenta también las notas ligadas a la anterior: se descartan por sus ligaduras en el MEI), y la cantidad de compases."""
    verovio.enableLog(verovio.LOG_OFF)
    verovio.setDefaultResourcePath(str(Path(verovio.__file__).parent / "data"))
    toolkit = verovio.toolkit()
    toolkit.setOptions({"breaks": "none"})
    if not toolkit.loadFile(str(path)):
        raise ValueError(f"Verovio no pudo cargar {path}")
    timemap = toolkit.renderToTimemap({"includeMeasures": True})
    measure_starts = [float(entry["qstamp"]) for entry in timemap if "measureOn" in entry]
    notes: dict[int, list[NoteKey]] = defaultdict(list)
    tie_continuations = set(re.findall(r'<tie [^>]*endid="#([^"]+)"', toolkit.getMEI({"removeIds": False})))
    measure = 0
    for entry in timemap:
        if "measureOn" in entry:
            measure += 1
        for note_id in entry.get("on", []):
            if REPEAT_SUFFIX.sub("", note_id) in tie_continuations:
                continue
            pitch = int(toolkit.getMIDIValuesForElement(note_id)["pitch"])
            notes[measure].append((pitch, _ticks(float(entry["qstamp"]) - measure_starts[measure - 1])))
    return notes, len(measure_starts)


def read_with_music21(path: Path) -> tuple[dict[int, list[NoteKey]], int]:
    """Inicios de nota por compás según music21, con las repeticiones desplegadas como en el MIDI y el timemap de
    Verovio; las notas ligadas a la anterior no cuentan."""
    score = music21.converter.parse(str(path)).expandRepeats()
    notes: dict[int, list[NoteKey]] = defaultdict(list)
    measure_count = 0
    for part in score.parts:
        measures = list(part.getElementsByClass(music21.stream.Measure))
        measure_count = max(measure_count, len(measures))
        for index, measure in enumerate(measures, start=1):
            for element in measure.recurse().notes:
                if element.duration.isGrace:
                    continue
                offset = float(element.getOffsetInHierarchy(measure))
                for note in element.notes if element.isChord else [element]:
                    if note.tie is not None and note.tie.type in ("stop", "continue"):
                        continue
                    notes[index].append((int(note.pitch.midi), _ticks(offset)))
    return notes, measure_count


def _unmatched(first: list[NoteKey], second: list[NoteKey]) -> list[NoteKey]:
    """Notas de `first` sin pareja en `second`, con la misma altura y un inicio a lo sumo TOLERANCE_TICKS lejos."""
    remaining: dict[int, list[int]] = defaultdict(list)
    for pitch, tick in second:
        remaining[pitch].append(tick)
    missing: list[NoteKey] = []
    for pitch, tick in sorted(first):
        candidates = remaining[pitch]
        match = next((other for other in candidates if abs(other - tick) <= TOLERANCE_TICKS), None)
        if match is None:
            missing.append((pitch, tick))
        else:
            candidates.remove(match)
    return missing


def compare_readings(path: Path) -> ReadingComparison:
    path = Path(path)
    verovio_notes, verovio_measures = read_with_verovio(path)
    music21_notes, music21_measures = read_with_music21(path)
    differences = []
    for measure in sorted(set(verovio_notes) | set(music21_notes)):
        left, right = verovio_notes.get(measure, []), music21_notes.get(measure, [])
        only_verovio, only_music21 = _unmatched(left, right), _unmatched(right, left)
        if only_verovio or only_music21:
            differences.append(MeasureDifference(measure, only_verovio, only_music21))
    return ReadingComparison(
        sum(len(notes) for notes in verovio_notes.values()), sum(len(notes) for notes in music21_notes.values()),
        verovio_measures, music21_measures, differences,
    )


def format_comparison(name: str, comparison: ReadingComparison) -> str:
    lines = [f"{name}: Verovio {comparison.verovio_notes} notas en {comparison.verovio_measures} compases, "
             f"music21 {comparison.music21_notes} notas en {comparison.music21_measures} compases, "
             f"{len(comparison.differences)} compases distintos"]
    for difference in comparison.differences:
        lines.append(f"  compás {difference.measure}: solo Verovio {_format_notes(difference.only_verovio)}; "
                     f"solo music21 {_format_notes(difference.only_music21)}")
    return "\n".join(lines)


def _format_notes(notes: list[NoteKey]) -> str:
    return "[" + " ".join(f"{pitch}@{tick / TICKS_PER_QUARTER:.3f}" for pitch, tick in notes) + "]"


def main(arguments: list[str]) -> int:
    if not arguments:
        print("Uso: python -m omr_tools.reading_check <archivo.musicxml> [...]", file=sys.stderr)
        return 2
    exit_code = 0
    for argument in arguments:
        comparison = compare_readings(Path(argument))
        print(format_comparison(Path(argument).name, comparison))
        if not comparison.is_equal:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
