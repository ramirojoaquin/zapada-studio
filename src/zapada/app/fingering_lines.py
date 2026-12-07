"""Líneas de digitación de los visores de vientos y fuelle (VIS-14, VIS-15, VIS-20, VIS-22, VIS-23, VIS-24), sin
interfaz: qué se toca en cada nota de una parte leída en un instrumento de la ficha.

Cada visor lee la parte en una ficha de su familia:

- Llaves (`woodwind`): saxos, flautas, quena, clarinetes, oboe, corno inglés y fagot, con la tabla de digitación de la
  ficha (data/fingerings). Una nota que la tabla no cubre (oboe y corno inglés desde Do#6 escrito, fagot desde Mib4,
  el altísimo) o que la tabla marca en duda se muestra como tal: nunca se inventa una digitación.
- Pistones (`valves`) y Vara (`slide`): los metales, por serie de armónicos (`instruments.brass`).
- Armónica (`harmonica`): agujero, soplar (`4`) o aspirar (`-4`) y bendas, en la tonalidad sugerida o elegida.
- Bandoneón (`bandoneon`): botón, mano y sentido del fuelle por camino de menor costo (`instruments.bandoneon`).
- Acordeón de botones (`button-accordion`): fila y botón del sistema C o B por camino de menor distancia de mano
  (`instruments.button_accordion`).

Los vientos tocan una nota a la vez: de una parte con acordes queda la más aguda de cada ataque (la melodía), cortada
donde empieza la siguiente. El bandoneón toca acordes con las 2 manos y lee todas las notas. Antes de digitar, cada
nota se corre la transposición de la app (TRK-13) y, si no entra en el instrumento, de octava (VIS-06).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import cache, lru_cache

import numpy as np

from zapada.curated_tracks import HEAD_INSTRUMENTS
from zapada.instruments import bandoneon, brass, button_accordion, harmonica, woodwind
from zapada.instruments.bandoneon import BandoneonChoice
from zapada.instruments.brass import BrassFingering
from zapada.instruments.button_accordion import AccordionButton
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.fingering_tables import WoodwindFingering
from zapada.instruments.harmonica import HarmonicaOption
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range

WOODWIND_VIEWER = "woodwind"
VALVES_VIEWER = "valves"
SLIDE_VIEWER = "slide"
HARMONICA_VIEWER = "harmonica"
BANDONEON_VIEWER = "bandoneon"
BUTTON_ACCORDION_VIEWER = "button-accordion"
FINGERING_VIEWERS = (WOODWIND_VIEWER, VALVES_VIEWER, SLIDE_VIEWER, HARMONICA_VIEWER, BANDONEON_VIEWER,
                     BUTTON_ACCORDION_VIEWER)
# Visores que tocan acordes y encienden todos los botones que suenan, con su tablatura de botones y sus anillos.
BUTTON_VIEWERS = (BANDONEON_VIEWER, BUTTON_ACCORDION_VIEWER)
# Ficha con la que lee cada visor una parte que no es de su familia (VIS-15: la trompeta en Sib por omisión).
DEFAULT_INSTRUMENT = {VALVES_VIEWER: "trumpet-bb", SLIDE_VIEWER: "trombone-tenor",
                      HARMONICA_VIEWER: "diatonic-harmonica", BANDONEON_VIEWER: "bandoneon",
                      BUTTON_ACCORDION_VIEWER: "button-accordion"}
SAXOPHONES = HEAD_INSTRUMENTS["saxophone"]
BANDONEON_LAYOUT = "bandoneon_142"
BUTTON_ACCORDION_INSTRUMENT = "button-accordion"
ONSET_TOLERANCE_SECONDS = 0.03
# Opciones que se guardan por obra en view.json (`stage.viewer_options`).
OPTION_INSTRUMENT = "instrument"
OPTION_PITCH = "pitch"
OPTION_KEY = "key"
OPTION_SYSTEM = "system"
OPTION_ROWS = "rows"
OPTION_RINGS = "rings"
RINGS_ON = "on"
PITCH_WRITTEN = "written"
PITCH_CONCERT = "concert"
PITCH_MODES = (PITCH_WRITTEN, PITCH_CONCERT)


@dataclass(frozen=True)
class WoodwindStep:
    """Una nota en una madera: la altura que suena (con la transposición de la app), la que se toca ya dentro del
    rango, la escrita, las octavas corridas y la digitación de la tabla (None si la tabla no la cubre)."""

    sounding: int
    shown: int
    written: int
    octaves: int
    fingering: WoodwindFingering | None
    alternates: int = 0

    @property
    def is_covered(self) -> bool:
        return self.fingering is not None


@dataclass(frozen=True)
class BrassStep:
    """Una nota en un metal: alturas como en `WoodwindStep`, los pistones o la posición sugeridos y las otras
    combinaciones que dan la misma nota."""

    sounding: int
    shown: int
    written: int
    octaves: int
    fingering: BrassFingering | None
    alternates: tuple[BrassFingering, ...] = ()

    @property
    def is_covered(self) -> bool:
        return self.fingering is not None


@dataclass(frozen=True)
class HarmonicaStep:
    """Una nota en la armónica: el agujero sugerido (None si ningún agujero la da en esa tonalidad) y los otros."""

    sounding: int
    shown: int
    octaves: int
    option: HarmonicaOption | None
    alternates: tuple[HarmonicaOption, ...] = ()

    @property
    def is_covered(self) -> bool:
        return self.option is not None


@dataclass(frozen=True)
class BandoneonNote:
    """Una nota del bandoneón: la altura que suena, la que se toca (dentro del rango) y el botón elegido."""

    sounding: int
    shown: int
    octaves: int
    choice: BandoneonChoice


@dataclass(frozen=True)
class BandoneonStep:
    """Un ataque del bandoneón (una nota o un acorde de las 2 manos) y el sentido del fuelle."""

    notes: tuple[BandoneonNote, ...]
    direction: str

    @property
    def is_covered(self) -> bool:
        return bool(self.notes)


@dataclass(frozen=True)
class ButtonAccordionNote:
    """Una nota del acordeón de botones: la altura que suena, la que se toca (dentro del rango), el botón elegido y
    los otros botones que la dan (vacío con 3 filas)."""

    sounding: int
    shown: int
    octaves: int
    button: AccordionButton
    alternatives: tuple[AccordionButton, ...]


@dataclass(frozen=True)
class ButtonAccordionStep:
    """Un ataque del acordeón de botones (una nota o un acorde)."""

    notes: tuple[ButtonAccordionNote, ...]

    @property
    def is_covered(self) -> bool:
        return bool(self.notes)


@dataclass(frozen=True)
class FingeringLine:
    """Los pasos de una parte en un instrumento, ordenados por inicio. `octave_shift` es la corrida más común de las
    notas que no entraban (0 si ninguna); `uncovered`, cuántas notas quedaron sin digitación (fuera de la tabla, sin
    agujero en esa tonalidad o sin botón). En el bandoneón `note_starts` y `note_ends` son de cada nota, para
    encender todos los botones que suenan a la vez."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    steps: tuple = ()
    octave_shift: int = 0
    uncovered: int = 0
    note_starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    note_ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    note_steps: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))

    def __len__(self) -> int:
        return len(self.steps)

    def sounding_index(self, seconds: float) -> int:
        """El paso que suena en `seconds` (el último que empezó, si se pisan), o -1."""
        position = int(np.searchsorted(self.starts, seconds, side="right")) - 1
        if position >= 0 and seconds < self.ends[position]:
            return position
        return -1

    def next_index(self, seconds: float) -> int:
        """El primer paso que empieza después de `seconds`, o -1."""
        position = int(np.searchsorted(self.starts, seconds, side="right"))
        return position if position < len(self.steps) else -1

    def sounding_notes(self, seconds: float) -> tuple[tuple[int, int], ...]:
        """Bandoneón: (paso, nota del paso) de las notas que suenan en `seconds`, aunque vengan de ataques
        anteriores (un bajo que se sostiene mientras se mueve la melodía)."""
        if not len(self.note_starts):
            return ()
        sounding = np.flatnonzero((self.note_starts <= seconds) & (seconds < self.note_ends))
        pairs = []
        for position in sounding:
            step = int(self.note_steps[position])
            first = int(np.searchsorted(self.note_steps, step, side="left"))
            pairs.append((step, int(position) - first))
        return tuple(pairs)


def find_catalog_instrument(instrument_id: str) -> Instrument | None:
    try:
        return load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return None


def is_valve_brass(instrument: Instrument) -> bool:
    return instrument.family == "brass" and instrument.valves is not None


def is_slide_brass(instrument: Instrument) -> bool:
    return instrument.family == "brass" and instrument.slide_positions is not None


def is_bandoneon(instrument: Instrument) -> bool:
    return instrument.layout == BANDONEON_LAYOUT


@cache
def viewer_instruments(viewer: str) -> tuple[Instrument, ...]:
    """Las fichas con las que puede leer cada visor (las de su familia: agregar una ficha la suma sin código)."""
    catalog = load_catalog()
    if viewer == WOODWIND_VIEWER:
        return tuple(instrument for instrument in catalog.by_family("woodwind") if instrument.fingering_table)
    if viewer == VALVES_VIEWER:
        return tuple(instrument for instrument in catalog.by_family("brass") if is_valve_brass(instrument))
    if viewer == SLIDE_VIEWER:
        return tuple(instrument for instrument in catalog.by_family("brass") if is_slide_brass(instrument))
    if viewer == HARMONICA_VIEWER:
        return catalog.by_family("harmonica")
    if viewer == BANDONEON_VIEWER:
        return tuple(instrument for instrument in catalog.instruments if is_bandoneon(instrument))
    if viewer == BUTTON_ACCORDION_VIEWER:
        return (catalog.get(BUTTON_ACCORDION_INSTRUMENT),)
    raise ValueError(f"visor de digitación desconocido: {viewer!r}")


def fingering_viewer_for(instrument: Instrument) -> str | None:
    """El visor de digitación nativo de una ficha (None si ninguno la lee)."""
    for viewer in FINGERING_VIEWERS:
        if any(candidate.id == instrument.id for candidate in viewer_instruments(viewer)):
            return viewer
    return None


@dataclass(frozen=True)
class ResolvedInstrument:
    """La ficha con la que el visor lee la parte y si es una sugerencia de la app (el tipo de saxo, VIS-14)."""

    instrument: Instrument
    is_suggested: bool = False


def resolve_instrument(viewer: str, part_instrument: str, chosen: str, sounding: np.ndarray) -> ResolvedInstrument:
    """La elegida en la barra si es de este visor; si no, la de la parte si es de este visor y no es un saxo; si no,
    en Llaves el saxo que mejor cubre el registro de la parte (sugerencia, editable) y en los demás la de omisión."""
    candidates = {instrument.id: instrument for instrument in viewer_instruments(viewer)}
    if chosen in candidates:
        return ResolvedInstrument(candidates[chosen])
    if part_instrument in candidates and part_instrument not in SAXOPHONES:
        return ResolvedInstrument(candidates[part_instrument])
    if viewer == WOODWIND_VIEWER:
        saxophones = [candidates[identifier] for identifier in SAXOPHONES if identifier in candidates]
        suggestions = woodwind.suggest_saxophones([int(midi) for midi in sounding], saxophones)
        if suggestions:
            return ResolvedInstrument(candidates[suggestions[0].instrument_id], is_suggested=True)
        if part_instrument in candidates:
            return ResolvedInstrument(candidates[part_instrument])
        return ResolvedInstrument(saxophones[0])
    return ResolvedInstrument(candidates[DEFAULT_INSTRUMENT[viewer]])


def melody_notes(starts: np.ndarray, ends: np.ndarray,
                 pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Una nota por ataque, la más aguda (los ataques a menos de 30 ms del anterior van juntos), cortada donde
    empieza la siguiente: lo que toca un instrumento de una sola voz."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    if not len(starts):
        return starts, ends, pitches
    order = np.argsort(starts, kind="stable")
    sorted_starts = starts[order]
    is_new = np.ones(len(order), dtype=bool)
    is_new[1:] = np.diff(sorted_starts) > ONSET_TOLERANCE_SECONDS
    group_firsts = np.flatnonzero(is_new)
    group_ends = np.append(group_firsts[1:], len(order))
    chosen = np.array([order[first + int(np.argmax(pitches[order[first:last]]))]
                       for first, last in zip(group_firsts, group_ends)], dtype=np.int64)
    melody_starts = sorted_starts[group_firsts]
    melody_ends = ends[chosen].copy()
    melody_ends[:-1] = np.minimum(melody_ends[:-1], melody_starts[1:])
    return melody_starts, melody_ends, pitches[chosen]


def most_common_shift(octaves: list[int]) -> int:
    moved = [value for value in octaves if value]
    return Counter(moved).most_common(1)[0][0] if moved else 0


def _fit(sounding: int, low: int, high: int) -> tuple[int, int, bool]:
    """(altura que se toca, octavas corridas, si entra en alguna octava)."""
    fit = fit_to_range(sounding, low, high)
    return fit.midi, fit.octaves, fit.adjustment is not RangeAdjustment.NO_FIT


def build_woodwind_line(starts, ends, pitches, instrument: Instrument, transpose: int = 0) -> FingeringLine:
    """La melodía de la parte en una madera con la digitación principal de su tabla."""
    line_starts, line_ends, line_pitches = melody_notes(starts, ends, pitches)
    steps, octaves = [], []
    fingerings_by_midi: dict[int, tuple[WoodwindFingering, ...]] = {}
    for pitch in line_pitches:
        sounding = int(pitch) + transpose
        shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
        if shown not in fingerings_by_midi:
            fingerings_by_midi[shown] = woodwind.woodwind_fingerings(instrument, shown) if fits else ()
        options = fingerings_by_midi[shown]
        steps.append(WoodwindStep(sounding, shown, woodwind.written_from_sounding(instrument, shown), shifted,
                                  options[0] if options else None, max(0, len(options) - 1)))
        octaves.append(shifted)
    return FingeringLine(line_starts, line_ends, tuple(steps), most_common_shift(octaves),
                         sum(1 for step in steps if not step.is_covered))


@lru_cache(maxsize=512)
def brass_fingerings(instrument: Instrument, sounding_midi: int) -> tuple[BrassFingering, ...]:
    """Pistones o posiciones de vara que dan la nota en ese metal, la sugerida primero."""
    if instrument.valves is not None:
        return brass.piston_fingerings(sounding_midi, instrument.harmonic_base, instrument.valves,
                                       instrument.trigger_base)
    return brass.slide_fingerings(sounding_midi, instrument.harmonic_base)


def build_brass_line(starts, ends, pitches, instrument: Instrument, transpose: int = 0) -> FingeringLine:
    """La melodía de la parte en un metal: pistones (trompeta, corno, tuba...) o posición de vara (trombones). Las
    alternativas no repiten pistones ni posición de la sugerida."""
    line_starts, line_ends, line_pitches = melody_notes(starts, ends, pitches)
    steps, octaves = [], []
    for pitch in line_pitches:
        sounding = int(pitch) + transpose
        shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
        options = brass_fingerings(instrument, shown) if fits else ()
        primary = options[0] if options else None
        alternates = []
        seen = {(primary.valves, primary.slide_position, primary.trigger)} if primary else set()
        for option in options[1:]:
            place = (option.valves, option.slide_position, option.trigger)
            if place not in seen:
                seen.add(place)
                alternates.append(option)
        steps.append(BrassStep(sounding, shown, shown - instrument.transposition, shifted, primary,
                               tuple(alternates)))
        octaves.append(shifted)
    return FingeringLine(line_starts, line_ends, tuple(steps), most_common_shift(octaves),
                         sum(1 for step in steps if not step.is_covered))


def harmonica_range(instrument: Instrument, key_name: str) -> tuple[int, int]:
    """El rango de la ficha (escrito para la armónica en Do) corrido a la tonalidad."""
    offset = harmonica.key_offset(key_name)
    return instrument.range_low + offset, instrument.range_high + offset


def suggest_key(instrument: Instrument, sounding: np.ndarray) -> str:
    """La tonalidad de armónica que toca más notas de la melodía sin bendas (Do sin notas)."""
    if not len(sounding):
        return harmonica.KEY_NAMES[0]
    return harmonica.suggest_harmonica_key([int(midi) for midi in sounding], instrument.layout)[0]


def _choose_hole(options: tuple[HarmonicaOption, ...], previous_hole: int | None) -> HarmonicaOption:
    """Sin benda ni corredera antes que con; entre esas, el agujero más cerca del anterior (y el más grave)."""

    def cost(option: HarmonicaOption) -> tuple:
        distance = abs(option.hole - previous_hole) if previous_hole is not None else 0
        return option.is_bend, option.slide, distance, option.hole

    return min(options, key=cost)


def build_harmonica_line(starts, ends, pitches, instrument: Instrument, key_name: str,
                         transpose: int = 0) -> FingeringLine:
    """La melodía en una armónica de esa tonalidad: agujero, soplar o aspirar y benda (solo la diatónica)."""
    line_starts, line_ends, line_pitches = melody_notes(starts, ends, pitches)
    low, high = harmonica_range(instrument, key_name)
    steps, octaves = [], []
    options_by_midi: dict[int, tuple[HarmonicaOption, ...]] = {}
    previous_hole = None
    for pitch in line_pitches:
        sounding = int(pitch) + transpose
        shown, shifted, fits = _fit(sounding, low, high)
        if shown not in options_by_midi:
            options_by_midi[shown] = (harmonica.harmonica_options(shown, key_name, instrument.layout)
                                      if fits else ())
        options = options_by_midi[shown]
        chosen = _choose_hole(options, previous_hole) if options else None
        if chosen is not None:
            previous_hole = chosen.hole
        steps.append(HarmonicaStep(sounding, shown, shifted, chosen,
                                   tuple(option for option in options if option != chosen)))
        octaves.append(shifted)
    return FingeringLine(line_starts, line_ends, tuple(steps), most_common_shift(octaves),
                         sum(1 for step in steps if not step.is_covered))


@lru_cache(maxsize=1)
def bandoneon_pitches() -> frozenset[int]:
    """Las alturas que da algún botón del bandoneón de 142 voces, abriendo o cerrando."""
    return frozenset(midi for button in bandoneon.load_layout() for midi in (button.open_midi, button.close_midi))


def _onset_groups(starts: np.ndarray) -> list[np.ndarray]:
    """Posiciones de las notas agrupadas por ataque (a menos de 30 ms del anterior), en orden de inicio."""
    order = np.argsort(starts, kind="stable")
    if not len(order):
        return []
    is_new = np.ones(len(order), dtype=bool)
    is_new[1:] = np.diff(starts[order]) > ONSET_TOLERANCE_SECONDS
    return np.split(order, np.flatnonzero(is_new)[1:])


def _chord_events(starts, ends, pitches, instrument: Instrument, transpose: int, is_playable):
    """Los ataques de la parte con todas sus notas (acordes incluidos) ya dentro del rango de la ficha y de lo que
    el instrumento toca (`is_playable(altura)`): ((inicio, fin, [(posición, suena, se toca, octavas)]), ...), las
    octavas corridas y cuántas notas quedaron sin botón."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    events: list[tuple[float, float, list[tuple[int, int, int, int]]]] = []
    octaves: list[int] = []
    uncovered = 0
    for group in _onset_groups(starts):
        notes = []
        seen: set[int] = set()
        for position in sorted(group, key=lambda index: pitches[index]):
            sounding = int(pitches[position]) + transpose
            shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
            if shown in seen:
                continue
            if not fits or not is_playable(shown):
                uncovered += 1
                continue
            seen.add(shown)
            notes.append((int(position), sounding, shown, shifted))
            octaves.append(shifted)
        if notes:
            events.append((float(starts[group].min()), float(ends[group].max()), notes))
    return events, octaves, uncovered


def _chord_line(starts, ends, events, steps, octaves, uncovered) -> FingeringLine:
    """La línea de un instrumento de acordes: un paso por ataque y los inicios y fines de cada nota."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    note_starts, note_ends, note_steps = [], [], []
    for step_index, (_, _, notes) in enumerate(events):
        for position, _, _, _ in notes:
            note_starts.append(starts[position])
            note_ends.append(ends[position])
            note_steps.append(step_index)
    return FingeringLine(np.array([start for start, _, _ in events], dtype=np.float64),
                         np.array([end for _, end, _ in events], dtype=np.float64), tuple(steps),
                         most_common_shift(octaves), uncovered, np.array(note_starts, dtype=np.float64),
                         np.array(note_ends, dtype=np.float64), np.array(note_steps, dtype=np.int32))


def build_bandoneon_line(starts, ends, pitches, instrument: Instrument, transpose: int = 0) -> FingeringLine:
    """Todas las notas de la parte (con acordes) en el bandoneón: botón, mano y sentido de cada una con el camino de
    menor costo, y el sentido del fuelle de cada ataque (el de la mayoría de sus notas)."""
    existing = bandoneon_pitches()
    events, octaves, uncovered = _chord_events(starts, ends, pitches, instrument, transpose, existing.__contains__)
    choices = iter(bandoneon.assign_bandoneon([shown for _, _, notes in events for _, _, shown, _ in notes]))
    steps = []
    for _, _, notes in events:
        step_notes = tuple(BandoneonNote(sounding, shown, shifted, next(choices))
                           for _, sounding, shown, shifted in notes)
        directions = Counter(note.choice.chosen.direction for note in step_notes)
        steps.append(BandoneonStep(step_notes, directions.most_common(1)[0][0]))
    return _chord_line(starts, ends, events, steps, octaves, uncovered)


def build_button_accordion_line(starts, ends, pitches, instrument: Instrument, system: str, row_count: int,
                                transpose: int = 0) -> FingeringLine:
    """Todas las notas de la parte (con acordes) en el acordeón de botones del sistema y las filas dados: botón de
    cada nota con el camino de menor distancia de mano."""
    pitch_range = range(button_accordion.LOWEST_MIDI, button_accordion.HIGHEST_MIDI + 1)
    events, octaves, uncovered = _chord_events(starts, ends, pitches, instrument, transpose, pitch_range.__contains__)
    choices = iter(button_accordion.assign_buttons(
        [shown for _, _, notes in events for _, _, shown, _ in notes], system, row_count))
    steps = []
    for _, _, notes in events:
        step_notes = []
        for _, sounding, shown, shifted in notes:
            button, alternatives = next(choices)
            step_notes.append(ButtonAccordionNote(sounding, shown, shifted, button, alternatives))
        steps.append(ButtonAccordionStep(tuple(step_notes)))
    return _chord_line(starts, ends, events, steps, octaves, uncovered)


def sounding_melody(starts, ends, pitches, transpose: int = 0) -> np.ndarray:
    """Las alturas que suenan de la melodía de la parte (para sugerir el saxo o la tonalidad de la armónica)."""
    return melody_notes(starts, ends, pitches)[2] + transpose

