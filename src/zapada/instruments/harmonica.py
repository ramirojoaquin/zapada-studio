"""Armónica (VIS-22): agujero, soplar o aspirar y tonalidad. Lógica pura sobre las disposiciones de data/layouts.

Convención de Zapada Studio (decisión 8): soplar = número positivo ("4"), aspirar = número negativo ("-4").
Cada ficha de armónica nombra su disposición en Do (`layout`): la diatónica usa la Richter de 10 agujeros y las
cromáticas la afinación solista de 12 o 16. La tonalidad de la armónica es la nota de su agujero 1 al soplar: la de Do
se corre por semitonos, en el camino más corto (la de Sol suena Sol3, la de Mi bemol suena Mi bemol4).

Diatónica: las bendas (aspirar o soplar y bajar 1 a 3 semitonos) salen de la tabla de la disposición y se activan por
defecto. Los overblows y overdraws (un semitono por encima de la otra nota del agujero) son avanzados y están apagados
por defecto. Cromática: la corredera sube un semitono cualquier agujero; no tiene bendas modeladas.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file
from zapada.instruments.model import HARMONICA_KINDS, InstrumentDataError
from zapada.instruments.notes import parse_note

# Tonalidades con su clase de altura (C = 0). El orden es el de búsqueda para sugerir una tonalidad.
PITCH_CLASS_BY_KEY = {
    "C": 0, "G": 7, "D": 2, "A": 9, "E": 4, "B": 11, "F#": 6, "Db": 1, "Ab": 8, "Eb": 3, "Bb": 10, "F": 5,
}
KEY_NAMES = tuple(PITCH_CLASS_BY_KEY)
CHROMATIC_SLIDE_SEMITONES = 1
RICHTER_LAYOUT = "harmonica_richter_c"
BEND_KINDS = ("draw", "blow")
ADVANCED_KINDS = ("overblow", "overdraw")


@dataclass(frozen=True)
class HarmonicaOption:
    """Un agujero que da la nota: número, si se sopla, si la corredera de cromática sube un semitono, cuántos semitonos
    baja la benda (0 sin benda) y si es un overblow (soplar) u overdraw (aspirar), los dos avanzados."""

    hole: int
    blow: bool
    slide: bool
    bend_semitones: int = 0
    overblow: bool = False
    overdraw: bool = False

    @property
    def symbol(self) -> str:
        return harmonica_symbol(self.hole, self.blow)

    @property
    def is_bend(self) -> bool:
        return self.bend_semitones > 0

    @property
    def is_advanced(self) -> bool:
        return self.overblow or self.overdraw


@dataclass(frozen=True)
class _Bend:
    hole: int
    kind: str
    midi: int


@dataclass(frozen=True)
class HarmonicaLayout:
    """Disposición en Do: tipo, (agujero, soplar, aspirar) en MIDI y técnicas que cambian la nota del agujero."""

    name: str
    kind: str
    holes: tuple[tuple[int, int, int], ...]
    bends: tuple[_Bend, ...]


def harmonica_symbol(hole: int, blow: bool) -> str:
    """Soplar = número positivo, aspirar = número negativo."""
    return str(hole) if blow else str(-hole)


@lru_cache(maxsize=8)
def load_harmonica_layout(layout_name: str) -> HarmonicaLayout:
    """Lee data/layouts/<layout_name>.toml y valida tipo, agujeros consecutivos y técnicas."""
    file_name = f"layouts/{layout_name}.toml"
    table = read_data_file(file_name)
    kind = table.get("kind")
    if kind not in HARMONICA_KINDS:
        raise InstrumentDataError(f"{file_name}: kind debe ser uno de {HARMONICA_KINDS}, no {kind!r}")
    if table.get("key") != "C":
        raise InstrumentDataError(f"{file_name}: la disposición se escribe en Do (key = \"C\")")
    holes = tuple((entry["number"], parse_note(entry["blow"]), parse_note(entry["draw"])) for entry in table["hole"])
    if [hole for hole, _, _ in holes] != list(range(1, len(holes) + 1)):
        raise InstrumentDataError(f"{file_name}: los agujeros deben ir numerados de 1 en adelante, sin saltos")
    notes_by_hole = {hole: (blow_midi, draw_midi) for hole, blow_midi, draw_midi in holes}
    bends = []
    for entry in table.get("bend", []):
        bend = _Bend(hole=entry["hole"], kind=entry["kind"], midi=parse_note(entry["note"]))
        _check_bend(bend, notes_by_hole, kind, file_name)
        bends.append(bend)
    return HarmonicaLayout(name=layout_name, kind=kind, holes=holes, bends=tuple(bends))


def _check_bend(bend: _Bend, notes_by_hole: dict[int, tuple[int, int]], kind: str, file_name: str) -> None:
    context = f"{file_name}: técnica {bend.kind!r} del agujero {bend.hole}"
    if kind != "diatonic":
        raise InstrumentDataError(f"{context}: solo la diatónica tiene bendas modeladas")
    if bend.hole not in notes_by_hole:
        raise InstrumentDataError(f"{context}: el agujero no existe")
    blow_midi, draw_midi = notes_by_hole[bend.hole]
    if bend.kind == "draw":
        is_valid = max(blow_midi + 1, draw_midi - 3) <= bend.midi < draw_midi
    elif bend.kind == "blow":
        is_valid = max(draw_midi + 1, blow_midi - 3) <= bend.midi < blow_midi
    elif bend.kind == "overblow":
        is_valid = blow_midi < draw_midi and bend.midi == draw_midi + 1
    elif bend.kind == "overdraw":
        is_valid = draw_midi < blow_midi and bend.midi == blow_midi + 1
    else:
        raise InstrumentDataError(f"{context}: tipo no válido; debe ser {BEND_KINDS + ADVANCED_KINDS}")
    if not is_valid:
        raise InstrumentDataError(f"{context}: la nota no corresponde a esa técnica en ese agujero")


def key_offset(key_name: str) -> int:
    """Semitonos que corre la armónica de esa tonalidad respecto a la de Do, por el camino más corto."""
    if key_name not in PITCH_CLASS_BY_KEY:
        raise ValueError(f"tonalidad de armónica no válida: {key_name!r}")
    pitch_class = PITCH_CLASS_BY_KEY[key_name]
    return pitch_class if pitch_class <= 6 else pitch_class - 12


def harmonica_options(
    midi: int,
    key_name: str = "C",
    layout_name: str = RICHTER_LAYOUT,
    include_bends: bool = True,
    include_advanced: bool = False,
) -> tuple[HarmonicaOption, ...]:
    """Agujeros que dan la nota en esa tonalidad y disposición. En cromática, también con la corredera.

    Las bendas (solo diatónica) se incluyen por defecto; overblows y overdraws (avanzados) solo si include_advanced.
    """
    layout = load_harmonica_layout(layout_name)
    offset = key_offset(key_name)
    options = []
    for hole, blow_midi, draw_midi in layout.holes:
        if blow_midi + offset == midi:
            options.append(HarmonicaOption(hole=hole, blow=True, slide=False))
        if draw_midi + offset == midi:
            options.append(HarmonicaOption(hole=hole, blow=False, slide=False))
        if layout.kind == "chromatic":
            if blow_midi + offset + CHROMATIC_SLIDE_SEMITONES == midi:
                options.append(HarmonicaOption(hole=hole, blow=True, slide=True))
            if draw_midi + offset + CHROMATIC_SLIDE_SEMITONES == midi:
                options.append(HarmonicaOption(hole=hole, blow=False, slide=True))
    notes_by_hole = {hole: (blow_midi, draw_midi) for hole, blow_midi, draw_midi in layout.holes}
    for bend in layout.bends:
        if bend.midi + offset != midi:
            continue
        blow_midi, draw_midi = notes_by_hole[bend.hole]
        if bend.kind == "overblow" and include_advanced:
            options.append(HarmonicaOption(hole=bend.hole, blow=True, slide=False, overblow=True))
        elif bend.kind == "overdraw" and include_advanced:
            options.append(HarmonicaOption(hole=bend.hole, blow=False, slide=False, overdraw=True))
        elif bend.kind == "draw" and include_bends:
            options.append(HarmonicaOption(hole=bend.hole, blow=False, slide=False,
                                           bend_semitones=draw_midi - bend.midi))
        elif bend.kind == "blow" and include_bends:
            options.append(HarmonicaOption(hole=bend.hole, blow=True, slide=False,
                                           bend_semitones=blow_midi - bend.midi))
    return tuple(options)


def suggest_harmonica_key(midis: list[int] | tuple[int, ...], layout_name: str = RICHTER_LAYOUT) -> tuple[str, float]:
    """Tonalidad que toca más notas de la melodía sin bendas, y la fracción cubierta. Empate: el orden de KEY_NAMES.

    Cada altura distinta se prueba una vez y pesa lo que se repite (una melodía larga tiene pocas alturas)."""
    if not midis:
        raise ValueError("una melodía vacía no tiene tonalidad sugerida")
    counts = Counter(midis)
    best_key, best_fraction = KEY_NAMES[0], -1.0
    for key_name in KEY_NAMES:
        covered = sum(count for midi, count in counts.items()
                      if harmonica_options(midi, key_name, layout_name, include_bends=False))
        fraction = covered / len(midis)
        if fraction > best_fraction:
            best_key, best_fraction = key_name, fraction
    return best_key, best_fraction
