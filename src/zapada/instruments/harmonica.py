"""Armónica (VIS-22): agujero, soplar o aspirar y tonalidad. Lógica pura.

Convención de Zapada (decisión 8): soplar = número positivo ("4"), aspirar = número negativo ("-4").
La tonalidad de la armónica es la nota de su agujero 1 al soplar: la del Do (Richter) se corre por semitonos, en el
camino más corto (la de Sol suena Sol3, la de Mi bemol suena Mi bemol4). Las bendas (un semitono bajado al aspirar o al
soplar) salen de la tabla de la Richter en Do y se activan por defecto. Los overblows (un semitono subido al soplar) son
avanzados y están apagados por defecto. La cromática no tiene bendas modeladas.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file
from zapada.instruments.notes import parse_note

# Tonalidades con su clase de altura (C = 0). El orden es el de búsqueda para sugerir una tonalidad.
PITCH_CLASS_BY_KEY = {
    "C": 0, "G": 7, "D": 2, "A": 9, "E": 4, "B": 11, "F#": 6, "Db": 1, "Ab": 8, "Eb": 3, "Bb": 10, "F": 5,
}
KEY_NAMES = tuple(PITCH_CLASS_BY_KEY)
CHROMATIC_SLIDE_SEMITONES = 1
HOLE_LAYOUT_FILE = "layouts/harmonica_richter_c.toml"
BEND_KINDS = ("draw", "blow", "overblow")


@dataclass(frozen=True)
class HarmonicaOption:
    """Un agujero que da la nota: número, si se sopla, si la palanca de cromática sube un semitono, si es una benda
    (un semitono bajado) y si es un overblow (un semitono subido, avanzado)."""

    hole: int
    blow: bool
    slide: bool
    bend: bool = False
    overblow: bool = False

    @property
    def symbol(self) -> str:
        return harmonica_symbol(self.hole, self.blow)


def harmonica_symbol(hole: int, blow: bool) -> str:
    """Soplar = número positivo, aspirar = número negativo."""
    return str(hole) if blow else str(-hole)


@lru_cache(maxsize=1)
def _richter_c_holes() -> tuple[tuple[int, int, int], ...]:
    """(agujero, nota al soplar, nota al aspirar) en MIDI, de la armónica en Do."""
    table = read_data_file(HOLE_LAYOUT_FILE)
    return tuple((entry["number"], parse_note(entry["blow"]), parse_note(entry["draw"])) for entry in table["hole"])


@lru_cache(maxsize=1)
def _richter_c_bends() -> tuple[tuple[int, str, int], ...]:
    """(agujero, tipo de benda, nota en MIDI) de la armónica en Do."""
    table = read_data_file(HOLE_LAYOUT_FILE)
    bends = []
    for entry in table.get("bend", []):
        if entry["kind"] not in BEND_KINDS:
            raise ValueError(f"tipo de benda no válido en {HOLE_LAYOUT_FILE}: {entry['kind']!r}")
        bends.append((entry["hole"], entry["kind"], parse_note(entry["note"])))
    return tuple(bends)


def key_offset(key_name: str) -> int:
    """Semitonos que corre la armónica de esa tonalidad respecto a la de Do, por el camino más corto."""
    if key_name not in PITCH_CLASS_BY_KEY:
        raise ValueError(f"tonalidad de armónica no válida: {key_name!r}")
    pitch_class = PITCH_CLASS_BY_KEY[key_name]
    return pitch_class if pitch_class <= 6 else pitch_class - 12


def harmonica_options(
    midi: int,
    key_name: str = "C",
    kind: str = "diatonic",
    include_bends: bool = True,
    include_overblows: bool = False,
) -> tuple[HarmonicaOption, ...]:
    """Agujeros que dan la nota en esa tonalidad. En cromática, también con la palanca (un semitono más).

    Las bendas (solo diatónica) se incluyen por defecto; los overblows (avanzados) solo si include_overblows.
    """
    if kind not in ("diatonic", "chromatic"):
        raise ValueError(f"tipo de armónica no válido: {kind!r}")
    offset = key_offset(key_name)
    options = []
    for hole, blow_midi, draw_midi in _richter_c_holes():
        if blow_midi + offset == midi:
            options.append(HarmonicaOption(hole=hole, blow=True, slide=False))
        if draw_midi + offset == midi:
            options.append(HarmonicaOption(hole=hole, blow=False, slide=False))
        if kind == "chromatic":
            if blow_midi + offset + CHROMATIC_SLIDE_SEMITONES == midi:
                options.append(HarmonicaOption(hole=hole, blow=True, slide=True))
            if draw_midi + offset + CHROMATIC_SLIDE_SEMITONES == midi:
                options.append(HarmonicaOption(hole=hole, blow=False, slide=True))
    if kind == "diatonic":
        for hole, bend_kind, bend_midi in _richter_c_bends():
            if bend_midi + offset != midi:
                continue
            if bend_kind == "overblow":
                if include_overblows:
                    options.append(HarmonicaOption(hole=hole, blow=True, slide=False, overblow=True))
            elif include_bends:
                options.append(HarmonicaOption(hole=hole, blow=bend_kind == "blow", slide=False, bend=True))
    return tuple(options)


def suggest_harmonica_key(midis: list[int] | tuple[int, ...], kind: str = "diatonic") -> tuple[str, float]:
    """Tonalidad que toca más notas de la melodía sin bendas, y la fracción cubierta. Empate: el orden de KEY_NAMES."""
    if not midis:
        raise ValueError("una melodía vacía no tiene tonalidad sugerida")
    best_key, best_fraction = KEY_NAMES[0], -1.0
    for key_name in KEY_NAMES:
        covered = sum(1 for midi in midis if harmonica_options(midi, key_name, kind))
        fraction = covered / len(midis)
        if fraction > best_fraction:
            best_key, best_fraction = key_name, fraction
    return best_key, best_fraction
