"""The notes of a score read with Verovio, the same reader that draws the staff in the app.

Starts from the already repaired MusicXML and returns the notes in quarter notes (not seconds): the time comes from
`renderToTimemap` with the repeats unfolded the way the viewer does it, the pitch from `getMIDIValuesForElement` and
the staff from the MEI that Verovio generates from the same score. Each note carries the id of the Verovio element
(`score_id`, stable thanks to `XML_ID_SEED`), with which the staff lights it up and jumps to it without matching by
time and pitch. Converting quarter notes to seconds (with the chosen tempo) is up to whoever writes notes.json and the
MIDI.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import verovio

from zapada.errors import CodedError
from zapada.score.verovio_ids import XML_ID_SEED

MEI_NAMESPACE = "{http://www.music-encoding.org/ns/mei}"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
REPEAT_SUFFIX = re.compile(r"-rend\d+$")  # Verovio repeats the ids of an unfolded section with this suffix
QUARTER_EPSILON = 1e-6  # the Verovio timemap delivers quarter notes in floating point
DEFAULT_VELOCITY = 90  # Verovio does not deliver the velocity; it is the one music21 gave when writing the MIDI
RIGHT_STAFF_HAND = "R"
LEFT_STAFF_HAND = "L"
PEDAL_DOWN, PEDAL_UP, PEDAL_BOUNCE = "down", "up", "bounce"


@dataclass(frozen=True)
class QuarterNote:
    """A sounding note: start and end in quarter notes from the beginning, with the repeats unfolded."""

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
    measure_starts: list[tuple[int, float]] = field(default_factory=list)  # (document measure, starting quarter note)


def strip_repeat_suffix(element_id: str) -> str:
    """The id the element has in the SVG: Verovio appends `-rendN` to that of the notes of a repeat."""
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
    """Figure that gives the beat (4 is the quarter note) after a `scoreDef` or `staffDef`; `current` if the meter does
    not change."""
    unit = _first_number(element.get("meter.unit"))
    for meter in element.iter(f"{MEI_NAMESPACE}meterSig"):
        unit = _first_number(meter.get("unit")) or unit
    return unit or current


@dataclass
class _Layout:
    """What the MEI knows and the timemap does not: staff of each note, ties and pedal per measure."""

    staff_of_note: dict[str, int] = field(default_factory=dict)
    measure_order: dict[str, int] = field(default_factory=dict)
    ties: list[tuple[str, str]] = field(default_factory=list)
    # measure: (quarter notes from its start, mark)
    pedals: dict[str, list[tuple[float, str]]] = field(default_factory=dict)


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
    """Start and end of each note (by id, with the repeat suffix), start of each measure and end of the score."""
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
    """For each note that ties to the next, the next one; only if it starts right where it ends (in an unfolded
    repeat the next note in the MEI may not be the one that follows in time)."""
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
    """Notes (tied ones merged into one), pedal, measures and staves of a MusicXML according to Verovio."""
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
        if len(staves) < 2 or number is None:
            hand = None
        else:
            hand = RIGHT_STAFF_HAND if number == staves[0] else LEFT_STAFF_HAND
        pitch = int(toolkit.getMIDIValuesForElement(note_id)["pitch"])
        reading.notes.append(QuarterNote(note_id, pitch, start, end, hand))
    reading.notes.sort(key=lambda note: (note.start, note.pitch))
    reading.measure_starts = [(layout.measure_order[strip_repeat_suffix(measure_id)], start)
                              for measure_id, start in measures
                              if strip_repeat_suffix(measure_id) in layout.measure_order]
    reading.pedal = _pedal_spans(layout, measures, end_of_score)
    return reading
