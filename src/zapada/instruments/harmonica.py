"""Harmonica (VIS-22): hole, blow or draw and key. Pure logic over the layouts in data/layouts.

Zapada Studio convention (decision 8): blow = positive number ("4"), draw = negative number ("-4"). Each
harmonica sheet names its layout in C (`layout`): the diatonic uses the 10-hole Richter and the chromatics the solo
tuning of 12 or 16. The harmonica's key is the note of its hole 1 when blowing: the C one is shifted by semitones,
along the shortest path (the G one sounds G3, the E flat one sounds E flat 4).

Diatonic: bends (draw or blow and lower by 1 to 3 semitones) come from the layout's table and are enabled by
default. Overblows and overdraws (a semitone above the other note of the hole) are advanced and off by default.
Chromatic: the slide raises any hole by a semitone; it has no modeled bends.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file
from zapada.instruments.model import HARMONICA_KINDS, InstrumentDataError
from zapada.instruments.notes import parse_note

# Keys with their pitch class (C = 0). The order is the search order to suggest a key.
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
    """A hole that gives the note: number, whether it is blown, whether the chromatic's slide raises a semitone, how
    many semitones the bend lowers (0 without a bend) and whether it is an overblow (blow) or overdraw (draw), both
    advanced."""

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
    """Layout in C: type, (hole, blow, draw) in MIDI and techniques that change the hole's note."""

    name: str
    kind: str
    holes: tuple[tuple[int, int, int], ...]
    bends: tuple[_Bend, ...]


def harmonica_symbol(hole: int, blow: bool) -> str:
    """Blow = positive number, draw = negative number."""
    return str(hole) if blow else str(-hole)


@lru_cache(maxsize=8)
def load_harmonica_layout(layout_name: str) -> HarmonicaLayout:
    """Reads data/layouts/<layout_name>.toml and validates type, consecutive holes and techniques."""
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
    """Semitones the harmonica of that key is shifted from the C one, along the shortest path."""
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
    """Holes that give the note in that key and layout. On the chromatic, also with the slide.

    Bends (diatonic only) are included by default; overblows and overdraws (advanced) only if include_advanced.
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
    """Key that plays the most notes of the melody without bends, and the fraction covered. Tie: the order of KEY_NAMES.

    Each distinct pitch is tested once and weighs as much as it repeats (a long melody has few pitches)."""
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
