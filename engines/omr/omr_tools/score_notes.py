"""Las notas de una partitura leídas con Verovio, el mismo lector que dibuja la pauta de la app.

Parte del MusicXML ya reparado y devuelve las notas en negras (no en segundos): el tiempo sale de `renderToTimemap` con
las repeticiones desplegadas como lo hace el visor, la altura de `getMIDIValuesForElement` y el pentagrama del MEI que
Verovio genera de la misma partitura. Cada nota lleva el id del elemento de Verovio (`score_id`, estable gracias a `XML_ID_SEED`), con el que la pauta
la enciende y salta a ella sin emparejar por tiempo y altura. Pasar de negras a segundos (con el tempo elegido) es cosa
de quien escribe notes.json y el MIDI.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import verovio

from piano_lab.errors import CodedError
from piano_lab.verovio_ids import XML_ID_SEED

MEI_NAMESPACE = "{http://www.music-encoding.org/ns/mei}"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
REPEAT_SUFFIX = re.compile(r"-rend\d+$")  # Verovio repite los id de una sección desplegada con este sufijo
QUARTER_EPSILON = 1e-6  # el mapa de tiempos de Verovio entrega negras en coma flotante
DEFAULT_VELOCITY = 90  # Verovio no entrega la intensidad; es la que daba music21 al escribir el MIDI
RIGHT_STAFF_HAND = "R"
LEFT_STAFF_HAND = "L"
PEDAL_DOWN, PEDAL_UP, PEDAL_BOUNCE = "down", "up", "bounce"


@dataclass(frozen=True)
class QuarterNote:
    """Una nota que suena: inicio y fin en negras desde el comienzo, con las repeticiones desplegadas."""

    score_id: str
    pitch: int
    start: float
    end: float
    hand: str | None


@dataclass(frozen=True)
class QuarterPedal:
    start: float
    end: float


@dataclass
class ScoreReading:
    notes: list[QuarterNote] = field(default_factory=list)
    pedal: list[QuarterPedal] = field(default_factory=list)
    measures: int = 0
    staves: int = 0
    measure_starts: list[tuple[int, float]] = field(default_factory=list)  # (compás del documento, negra de inicio)


def strip_repeat_suffix(element_id: str) -> str:
    """El id que tiene el elemento en el SVG: Verovio agrega `-rendN` al de las notas de una repetición."""
    return REPEAT_SUFFIX.sub("", element_id)


def _load_toolkit(musicxml: Path) -> verovio.toolkit:
    verovio.enableLog(verovio.LOG_OFF)
    verovio.setDefaultResourcePath(str(Path(verovio.__file__).parent / "data"))
    toolkit = verovio.toolkit()
    toolkit.setOptions({"breaks": "none", "xmlIdSeed": XML_ID_SEED})
    if not toolkit.loadFile(str(musicxml)):
        raise CodedError("score-unreadable", "Verovio could not load the file", name=musicxml.name)
    return toolkit


def _first_number(value: str | None) -> int | None:
    match = re.match(r"\s*(\d+)", value or "")
    return int(match.group(1)) if match else None


def _beat_unit(element: ET.Element, current: int) -> int:
    """Figura que da el pulso (4 es la negra) tras un `scoreDef` o `staffDef`; `current` si no cambia el compás."""
    unit = _first_number(element.get("meter.unit"))
    for meter in element.iter(f"{MEI_NAMESPACE}meterSig"):
        unit = _first_number(meter.get("unit")) or unit
    return unit or current


@dataclass
class _Layout:
    """Lo que el MEI sabe y el mapa de tiempos no: pentagrama de cada nota, ligaduras y pedal por compás."""

    staff_of_note: dict[str, int] = field(default_factory=dict)
    measure_order: dict[str, int] = field(default_factory=dict)
    ties: list[tuple[str, str]] = field(default_factory=list)
    pedals: dict[str, list[tuple[float, str]]] = field(default_factory=dict)  # compás: (negras desde su inicio, marca)


def _read_layout(mei: str) -> _Layout:
    layout = _Layout()
    unit = 4
    for element in ET.fromstring(mei).iter():
        tag = element.tag.removeprefix(MEI_NAMESPACE)
        if tag in ("scoreDef", "staffDef"):
            unit = _beat_unit(element, unit)
        elif tag == "measure":
            measure_id = element.get(XML_ID, "")
            layout.measure_order[measure_id] = len(layout.measure_order)
            for staff in element.findall(f"{MEI_NAMESPACE}staff"):
                for note in staff.iter(f"{MEI_NAMESPACE}note"):
                    number = _first_number(note.get("staff")) or _first_number(staff.get("n"))
                    if number is not None:
                        layout.staff_of_note[note.get(XML_ID, "")] = number
            for tie in element.findall(f"{MEI_NAMESPACE}tie"):
                start, end = (tie.get("startid") or "").lstrip("#"), (tie.get("endid") or "").lstrip("#")
                if start and end:
                    layout.ties.append((start, end))
            for pedal in element.findall(f"{MEI_NAMESPACE}pedal"):
                beat = pedal.get("tstamp")
                direction = pedal.get("dir")
                if beat and direction in (PEDAL_DOWN, PEDAL_UP, PEDAL_BOUNCE):
                    quarters = (float(beat) - 1.0) * 4.0 / unit
                    layout.pedals.setdefault(measure_id, []).append((quarters, direction))
    return layout


def _sounding_spans(timemap: list[dict]) -> tuple[dict[str, tuple[float, float]], list[tuple[str, float]], float]:
    """Inicio y fin de cada nota (por id, con el sufijo de repetición), inicio de cada compás y fin de la partitura."""
    on: dict[str, float] = {}
    off: dict[str, float] = {}
    measures: list[tuple[str, float]] = []
    for entry in timemap:
        quarter = float(entry["qstamp"])
        if "measureOn" in entry:
            measures.append((entry["measureOn"], quarter))
        on.update({note_id: quarter for note_id in entry.get("on", ())})
        off.update({note_id: quarter for note_id in entry.get("off", ())})
    end_of_score = float(timemap[-1]["qstamp"]) if timemap else 0.0
    return {note_id: (start, off.get(note_id, end_of_score)) for note_id, start in on.items()}, measures, end_of_score


def _tied_chains(spans: dict[str, tuple[float, float]], ties: list[tuple[str, str]]) -> dict[str, str]:
    """De cada nota que ata a la siguiente, la siguiente; solo si empieza justo donde termina (en una repetición
    desplegada la nota siguiente en el MEI puede no ser la que sigue en el tiempo)."""
    by_base: dict[str, list[str]] = {}
    for note_id in spans:
        by_base.setdefault(strip_repeat_suffix(note_id), []).append(note_id)
    following: dict[str, str] = {}
    for start_id, end_id in ties:
        for note_id in by_base.get(start_id, ()):
            suffix = note_id[len(start_id):]
            target = end_id + suffix
            if target in spans and abs(spans[note_id][1] - spans[target][0]) < QUARTER_EPSILON:
                following[note_id] = target
    return following


def _pedal_spans(layout: _Layout, measures: list[tuple[str, float]], end_of_score: float) -> list[QuarterPedal]:
    marks: list[tuple[float, str]] = []
    for occurrence_id, measure_start in measures:
        base_id = strip_repeat_suffix(occurrence_id)
        marks.extend((measure_start + offset, direction) for offset, direction in layout.pedals.get(base_id, ()))
    spans: list[QuarterPedal] = []
    pressed: float | None = None
    for quarter, direction in sorted(marks, key=lambda mark: mark[0]):
        if direction == PEDAL_DOWN and pressed is None:
            pressed = quarter
        elif direction in (PEDAL_UP, PEDAL_BOUNCE) and pressed is not None:
            spans.append(QuarterPedal(pressed, quarter))
            pressed = None
        if direction == PEDAL_BOUNCE and pressed is None:
            pressed = quarter
    if pressed is not None:
        spans.append(QuarterPedal(pressed, end_of_score))
    return [span for span in spans if span.end - span.start > QUARTER_EPSILON]


def read_score(musicxml: Path) -> ScoreReading:
    """Notas (ligadas fundidas en una sola), pedal, compases y pentagramas de un MusicXML según Verovio."""
    toolkit = _load_toolkit(Path(musicxml))
    timemap = toolkit.renderToTimemap({"includeMeasures": True, "includeRests": False})
    spans, measures, end_of_score = _sounding_spans(timemap)
    layout = _read_layout(toolkit.getMEI({"removeIds": False}))
    following = _tied_chains(spans, layout.ties)
    continuations = set(following.values())
    staves = sorted(set(layout.staff_of_note.values()))
    reading = ScoreReading(measures=len({strip_repeat_suffix(measure_id) for measure_id, _ in measures}),
                           staves=len(staves))
    for note_id, (start, _) in spans.items():
        if note_id in continuations:
            continue
        last = note_id
        while last in following:
            last = following[last]
        end = spans[last][1]
        if end - start < QUARTER_EPSILON:
            continue
        number = layout.staff_of_note.get(strip_repeat_suffix(note_id))
        hand = None if len(staves) < 2 or number is None else RIGHT_STAFF_HAND if number == staves[0] else LEFT_STAFF_HAND
        pitch = int(toolkit.getMIDIValuesForElement(note_id)["pitch"])
        reading.notes.append(QuarterNote(note_id, pitch, start, end, hand))
    reading.notes.sort(key=lambda note: (note.start, note.pitch))
    reading.measure_starts = [(layout.measure_order[strip_repeat_suffix(measure_id)], start)
                              for measure_id, start in measures if strip_repeat_suffix(measure_id) in layout.measure_order]
    reading.pedal = _pedal_spans(layout, measures, end_of_score)
    return reading
