"""Tempo de una partitura importada: la marca de metrónomo si la trae; si no, la palabra de tempo (Adagio, Allegro...)
con el punto medio de su rango convencional; si no, 120.

Los rangos son los de la lista de indicaciones de tempo del artículo "Tempo" de Wikipedia (consultado el 2026-11-28),
en pulsos por minuto aproximados para un compás de 4/4: una palabra sola nunca fija un metrónomo exacto (el propio
artículo lo aclara), por eso se toma el punto medio y el usuario puede cambiarlo desde la app (set_tempo.py).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BPM = 120.0
# Texto de la partitura donde puede estar la palabra: Audiveris la lee como título, compositor o palabras sueltas
TEXT_TAGS = ("words", "credit-words", "movement-title", "work-title", "creator")
# Duración en negras de la figura que lleva la marca de metrónomo
BEAT_UNIT_QUARTERS = {"whole": 4.0, "half": 2.0, "quarter": 1.0, "eighth": 0.5, "16th": 0.25}
# Rango de pulsos por minuto de cada palabra; los dos extremos iguales son los que el artículo da abiertos ("y menos", "y más")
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
# La palabra más larga primero: "allegro moderato" gana a "allegro" en la misma posición
WORD_PATTERN = re.compile(r"\b(" + "|".join(sorted(map(re.escape, TEMPO_RANGES), key=len, reverse=True)) + r")\b",
                          re.IGNORECASE)
NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class TempoChoice:
    """`source`: metronome (marca de la partitura), word (palabra de tempo), default o manual (lo fijó el usuario)."""

    bpm: float
    source: str
    word: str = ""

    def to_report(self) -> dict:
        return {"bpm": self.bpm, "source": self.source, **({"word": self.word} if self.word else {})}


def tempo_from_word(text: str) -> TempoChoice | None:
    """La primera palabra de tempo del texto con el punto medio de su rango; None si no hay ninguna."""
    match = WORD_PATTERN.search(text)
    if match is None:
        return None
    word = match.group(1).lower()
    low, high = TEMPO_RANGES[word]
    return TempoChoice(round((low + high) / 2, 1), "word", word)


def beats_per_minute(metronome: ET.Element) -> float | None:
    """Negras por minuto de una marca <metronome> (una negra con puntillo a 60 son 90 negras por minuto)."""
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
    """La marca de metrónomo o `<sound tempo>` más temprana del MusicXML; sin ella, la palabra de tempo que aparezca
    primero en sus textos; sin ninguna, 120."""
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
        if element.tag in TEXT_TAGS and element.text:
            if (choice := tempo_from_word(element.text)) is not None:
                return choice
    return TempoChoice(DEFAULT_BPM, "default")



@dataclass(frozen=True)
class TempoMark:
    """Un cambio de tempo dentro de la partitura: compás (posición en el documento, desde 0), negras desde su inicio."""

    measure: int
    offset: float
    bpm: float


def _direction_bpm(direction: ET.Element) -> float | None:
    """El tempo que fija una `<direction>`: su marca de metrónomo o `<sound tempo>`; si no, su palabra de tempo."""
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
    """Los cambios de tempo del primer instrumento, en orden: marcas de metrónomo y palabras de tempo con su posición
    exacta en el compás (se sigue la cuenta de divisiones con notas, acordes, `<backup>` y `<forward>`)."""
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
