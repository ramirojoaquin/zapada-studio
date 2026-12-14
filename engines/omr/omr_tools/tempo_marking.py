"""Tempo of an imported score: the metronome mark if it has one; otherwise the tempo word (Adagio, Allegro...)
with the midpoint of its conventional range; otherwise 120.

The ranges are those of the list of tempo markings in the Wikipedia article "Tempo" (consulted on 2026-11-28), in
approximate beats per minute for a 4/4 measure: a word alone never fixes an exact metronome (the article itself says
so), which is why the midpoint is taken and the user can change it from the app (set_tempo.py).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BPM = 120.0
# Score text where the word may be: Audiveris reads it as title, composer or loose words
TEXT_TAGS = ("words", "credit-words", "movement-title", "work-title", "creator")
# Duration in quarter notes of the figure that carries the metronome mark
BEAT_UNIT_QUARTERS = {"whole": 4.0, "half": 2.0, "quarter": 1.0, "eighth": 0.5, "16th": 0.25}
# Range of beats per minute of each word; the two equal ends are those the article gives as open ("and below", "and
# above")
TEMPO_RANGES: dict[str, tuple[float, float]] = {
    "larghissimo": (24, 24),
    "adagissimo": (24, 40),
    "grave": (24, 40),
    "largo": (40, 66),
    "larghetto": (44, 66),
    "lento": (40, 60),
    "adagio": (44, 66),
    "adagietto": (46, 80),
    "andante": (56, 108),
    "andantino": (80, 108),
    "marcia moderato": (66, 80),
    "andante moderato": (80, 108),
    "moderato": (108, 120),
    "allegretto": (112, 120),
    "allegro moderato": (116, 120),
    "allegro": (120, 156),
    "molto allegro": (124, 156),
    "allegro vivace": (124, 156),
    "vivace": (156, 176),
    "vivacissimo": (172, 176),
    "allegrissimo": (172, 176),
    "presto": (168, 200),
    "prestissimo": (200, 200),
}
# Longest word first: "allegro moderato" beats "allegro" at the same position
WORD_PATTERN = re.compile(r"\b(" + "|".join(sorted(map(re.escape, TEMPO_RANGES), key=len, reverse=True)) + r")\b",
                          re.IGNORECASE)
NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class TempoChoice:
    """`source`: metronome (mark of the score), word (tempo word), default or manual (set by the user)."""

    bpm: float
    source: str
    word: str = ""

    def to_report(self) -> dict:
        return {"bpm": self.bpm, "source": self.source, **({"word": self.word} if self.word else {})}


def tempo_from_word(text: str) -> TempoChoice | None:
    """The first tempo word of the text with the midpoint of its range; None if there is none."""
    match = WORD_PATTERN.search(text)
    if match is None:
        return None
    word = match.group(1).lower()
    low, high = TEMPO_RANGES[word]
    return TempoChoice(round((low + high) / 2, 1), "word", word)


def beats_per_minute(metronome: ET.Element) -> float | None:
    """Quarter notes per minute of a <metronome> mark (a dotted quarter at 60 is 90 quarter notes per minute)."""
    unit = metronome.findtext("beat-unit")
    per_minute = NUMBER_PATTERN.search(metronome.findtext("per-minute") or "")
    if unit not in BEAT_UNIT_QUARTERS or per_minute is None:
        return None
    quarters = BEAT_UNIT_QUARTERS[unit]
    dotted = quarters
    for _ in metronome.findall("beat-unit-dot"):
        dotted /= 2
        quarters += dotted
    return round(float(per_minute.group().replace(",", ".")) * quarters, 1)


def choose_tempo(musicxml: Path) -> TempoChoice:
    """The earliest metronome mark or `<sound tempo>` of the MusicXML; without it, the tempo word that appears
    first in its texts; without any, 120."""
    root = ET.parse(musicxml).getroot()
    for element in root.iter():
        if element.tag == "metronome":
            bpm = beats_per_minute(element)
        elif element.tag == "sound" and element.get("tempo"):
            bpm = float(element.get("tempo"))
        else:
            continue
        if bpm and bpm > 0:
            return TempoChoice(bpm, "metronome")
    for element in root.iter():
        if element.tag in TEXT_TAGS and element.text and (choice := tempo_from_word(element.text)) is not None:
            return choice
    return TempoChoice(DEFAULT_BPM, "default")



@dataclass(frozen=True)
class TempoMark:
    """A tempo change inside the score: measure (position in the document, from 0), quarter notes from its start."""

    measure: int
    offset: float
    bpm: float


def _direction_bpm(direction: ET.Element) -> float | None:
    """The tempo a `<direction>` sets: its metronome mark or `<sound tempo>`; otherwise its tempo word."""
    for element in direction.iter():
        if element.tag == "metronome":
            bpm = beats_per_minute(element)
        elif element.tag == "sound" and element.get("tempo"):
            bpm = float(element.get("tempo"))
        else:
            continue
        if bpm and bpm > 0:
            return bpm
    for words in direction.iter("words"):
        if words.text and (choice := tempo_from_word(words.text)) is not None:
            return choice.bpm
    return None


def read_tempo_marks(musicxml: Path) -> list[TempoMark]:
    """The tempo changes of the first instrument, in order: metronome marks and tempo words with their exact
    position in the measure (the division count is followed through notes, chords, `<backup>` and `<forward>`)."""
    part = ET.parse(musicxml).getroot().find("part")
    marks: list[TempoMark] = []
    if part is None:
        return marks
    divisions = 1.0
    for index, measure in enumerate(part.findall("measure")):
        position = 0.0
        for element in measure:
            if element.tag == "attributes" and element.findtext("divisions"):
                divisions = float(element.findtext("divisions"))
            elif element.tag == "note":
                duration = float(element.findtext("duration") or 0)
                if element.find("chord") is None:
                    position += duration
            elif element.tag == "backup":
                position -= float(element.findtext("duration") or 0)
            elif element.tag == "forward":
                position += float(element.findtext("duration") or 0)
            elif element.tag == "direction" and (bpm := _direction_bpm(element)) is not None:
                marks.append(TempoMark(index, max(position, 0.0) / divisions, bpm))
    return marks
