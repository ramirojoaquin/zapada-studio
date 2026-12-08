"""Qué partes lleva la partitura completa y cómo se escribe cada una: orden de partitura, clave, transposición y tipo
de pentagrama. Lógica pura, sin música ni archivos de notas (el motor de partitura, engines/omr, arma el MusicXML con
esto). Los datos de cada instrumento salen de la ficha del catálogo, sin tablas propias.

Orden de partitura (SCORE_FAMILY_ORDER): vientos, percusión, voz, teclados, cuerdas pulsadas, bajo, cuerdas
frotadas. Dentro de cada grupo manda el orden del catálogo y, si empata, el nombre de la pista.

Transposición: la ficha dice sonido real menos escrito, en semitonos. Si es de octavas (guitarra y bajo, -12), las
notas se guardan a su altura real y la clave lleva la octava (8vb); si no (clarinete en Si bemol, saxos), la parte se
escribe en su tono, con `<transpose>` en el MusicXML y la armadura corrida."""
from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from statistics import median

from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.works.parts import MIX_PART, REASON_SILENT, available_parts
from zapada.works.pipeline import NOTE_SOURCE_ORDER, score_source
from zapada.transcription.track_notes import DRUM_KIT, transcription_family
from zapada.works.work import WorkPaths

SCORE_FAMILY_ORDER = ("woodwind", "brass", "percussion", "voice", "keyboard", "plucked", "bass", "bowed", "generic")
FAMILY_GROUP = {"harmonica": "woodwind", "fretted": "plucked"}
STAFF_GRAND = "grand"
STAFF_SINGLE = "single"
STAFF_PERCUSSION = "percussion"
SINGLE_STAFF_KEYBOARDS = frozenset({"melodica"})
FIXED_CLEF_SIGN = {"guitar": "G", "voice": "G", "bass": "F"}
CLEF_SPLIT_PITCH = 60  # el do central: desde ahí hacia arriba, clave de sol
ALTO_INSTRUMENTS = frozenset({"viola"})
OCTAVE = 12
LYRICS_TRACKS = ("lead_vocals", "vocals")
PIANO_TRACK = "piano"
FALLBACK_INSTRUMENT = "roll"


@dataclass(frozen=True)
class ClefSpec:
    """sign: G, F, C o percussion; line: la línea del pentagrama donde cae; octave_change: 8vb es -1."""

    sign: str
    line: int
    octave_change: int = 0


@dataclass(frozen=True)
class ScorePart:
    """Una parte de la partitura. `source` es la fuente de sus notas. `transposition` es la de la ficha (sonido real
    menos escrito) cuando no es de octavas y la parte se escribe en otro tono; si es de octavas va en la clave
    (`clef.octave_change`) y aquí queda en 0."""

    track: str
    source: str
    name: str
    instrument: str
    family: str
    staff: str
    clef: ClefSpec
    transposition: int = 0
    has_lyrics: bool = False


def score_family(instrument: Instrument) -> str:
    """El grupo de la partitura al que pertenece una ficha (SCORE_FAMILY_ORDER)."""
    transcribed = transcription_family(instrument)
    if transcribed == "bass":
        return "bass"
    if transcribed == "guitar":
        return "plucked"
    return FAMILY_GROUP.get(instrument.family, instrument.family)


def split_transposition(semitones: int) -> tuple[int, int]:
    """(octavas, semitonos restantes) de una transposición de la ficha: -14 es (-1, -2)."""
    octaves = int(semitones / OCTAVE)
    return octaves, semitones - octaves * OCTAVE


def part_staff(instrument: Instrument) -> str:
    if instrument.id == DRUM_KIT:
        return STAFF_PERCUSSION
    if instrument.family == "keyboard" and instrument.id not in SINGLE_STAFF_KEYBOARDS:
        return STAFF_GRAND
    return STAFF_SINGLE


def written_midpoint(instrument: Instrument, pitches: list[int]) -> float | None:
    """La altura escrita media de una parte: la de su rango (estable aunque cambien las notas) o, sin rango, la de sus
    notas."""
    if instrument.range_low is not None and instrument.range_high is not None:
        return (instrument.range_low + instrument.range_high) / 2 - instrument.transposition
    return median(pitches) - instrument.transposition if pitches else None


def clef_for(instrument: Instrument, pitches: list[int] | None = None) -> ClefSpec:
    """La clave de una parte. Guitarra y voz van en sol, el bajo en fa, la batería en su clave; el resto según su
    altura escrita (la viola en do). La octava sale de la transposición cuando es de octavas."""
    if part_staff(instrument) == STAFF_PERCUSSION:
        return ClefSpec("percussion", 2)
    octaves, remainder = split_transposition(instrument.transposition)
    octave_change = 0 if remainder else octaves
    sign = FIXED_CLEF_SIGN.get(transcription_family(instrument))
    if sign is None and instrument.id in ALTO_INSTRUMENTS:
        return ClefSpec("C", 3, octave_change)
    if sign is None:
        middle = written_midpoint(instrument, pitches or [])
        sign = "G" if middle is None or middle >= CLEF_SPLIT_PITCH else "F"
    return ClefSpec(sign, 2 if sign == "G" else 4, octave_change)


def order_key(instrument: Instrument, track: str) -> tuple:
    instruments = load_catalog().instruments
    catalog_index = next((index for index, entry in enumerate(instruments) if entry.id == instrument.id), 0)
    is_unpitched = instrument.family == "percussion" and not instrument.is_pitched
    return SCORE_FAMILY_ORDER.index(score_family(instrument)), is_unpitched, catalog_index, track


def build_score_part(track: str, source: str, name: str, instrument: Instrument, has_lyrics: bool = False,
                     pitches: list[int] | None = None) -> ScorePart:
    _, remainder = split_transposition(instrument.transposition)
    return ScorePart(track=track, source=source, name=name, instrument=instrument.id, family=score_family(instrument),
                     staff=part_staff(instrument), clef=clef_for(instrument, pitches),
                     transposition=instrument.transposition if remainder else 0, has_lyrics=has_lyrics)


def number_repeated_names(parts: list[ScorePart]) -> list[ScorePart]:
    """Dos partes con el mismo nombre (dos guitarras) se numeran para distinguirlas en la partitura."""
    totals: dict[str, int] = {}
    for part in parts:
        totals[part.name] = totals.get(part.name, 0) + 1
    seen: dict[str, int] = {}
    result = []
    for part in parts:
        if totals[part.name] > 1:
            seen[part.name] = seen.get(part.name, 0) + 1
            part = replace(part, name=f"{part.name} {seen[part.name]}")
        result.append(part)
    return result


def known_instrument(instrument_id: str) -> Instrument:
    """La ficha de un instrumento; si ya no existe en el catálogo, la genérica (con aviso)."""
    catalog = load_catalog()
    try:
        return catalog.get(instrument_id)
    except InstrumentNotFoundError:
        print(f"Aviso: no hay ficha de {instrument_id!r}; la parte se escribe como {FALLBACK_INSTRUMENT}", file=sys.stderr)
        return catalog.get(FALLBACK_INSTRUMENT)


def select_score_parts(paths: WorkPaths) -> list[ScorePart]:
    """Las partes de la partitura de una obra, en orden de partitura. Una pista entra si tiene notas y no está
    silenciada. Sin pistas transcritas (un piano solo, un MIDI) queda una sola parte, el piano, con las notas de
    la fuente principal, como antes."""
    catalog = load_catalog()
    candidates = [part for part in available_parts(paths.root)
                  if part.track != MIX_PART and part.has_notes and part.reason != REASON_SILENT and not part.line]
    if not candidates:
        piano = catalog.get(PIANO_TRACK)
        return [build_score_part(PIANO_TRACK, score_source(paths) or NOTE_SOURCE_ORDER[0], piano.name, piano)]
    lyric_track = next((track for track in LYRICS_TRACKS if any(part.track == track for part in candidates)), "")
    ranked = []
    for part in candidates:
        instrument = known_instrument(part.instrument)
        score_part = build_score_part(part.track, part.notes_source, part.name or instrument.name, instrument,
                                      has_lyrics=part.track == lyric_track)
        ranked.append((order_key(instrument, part.track), score_part))
    return number_repeated_names([part for _, part in sorted(ranked, key=lambda pair: pair[0])])
