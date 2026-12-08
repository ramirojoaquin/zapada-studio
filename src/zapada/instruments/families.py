"""Algoritmo de cada familia: qué calcula el visor para cada nota de una parte. Un solo punto de entrada por familia.

Cada algoritmo recibe la ficha y los eventos (listas de notas MIDI en altura real que suenan juntas) y devuelve, por
evento, una tupla con el resultado de cada nota. Agregar un instrumento a una familia no cambia nada aquí.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

from zapada.instruments import bandoneon, bowed, brass, fretted, harmonica, percussion, woodwind
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import fit_to_range

Events = Sequence[Sequence[int]]
FamilyAlgorithm = Callable[[Instrument, Events], tuple]


def _keyboard(instrument: Instrument, events: Events) -> tuple:
    if instrument.layout == "bandoneon_142":
        flat = [midi for event in events for midi in event]
        choices = iter(bandoneon.assign_bandoneon(flat))
        return tuple(tuple(next(choices) for _ in event) for event in events)
    return _fit_each_note(instrument, events)


def _fit_each_note(instrument: Instrument, events: Events) -> tuple:
    if not instrument.is_pitched:
        raise ValueError(f"{instrument.id} no tiene altura: no se puede ajustar a un rango")
    return tuple(tuple(fit_to_range(midi, instrument.range_low, instrument.range_high) for midi in event) for event in events)


def _fretted(instrument: Instrument, events: Events) -> tuple:
    return fretted.assign_frets(events, instrument.strings, instrument.frets or 0)


def _bowed(instrument: Instrument, events: Events) -> tuple:
    flat = [midi for event in events for midi in event]
    options = iter(bowed.assign_bowed(flat, instrument.strings))
    return tuple(tuple(next(options) for _ in event) for event in events)


def _woodwind(instrument: Instrument, events: Events) -> tuple:
    """Por nota: altura real, nota escrita, ajuste al rango y digitaciones de la nota ya ajustada."""
    results = []
    for event in events:
        notes = []
        for midi in event:
            fit = fit_to_range(midi, instrument.range_low, instrument.range_high)
            fingerings = woodwind.woodwind_fingerings(instrument, fit.midi)
            notes.append((midi, woodwind.written_from_sounding(instrument, midi), fit, fingerings))
        results.append(tuple(notes))
    return tuple(results)


def _brass(instrument: Instrument, events: Events) -> tuple:
    if instrument.valves is not None:
        return tuple(
            tuple(
                brass.piston_fingerings(midi, instrument.harmonic_base, instrument.valves, instrument.trigger_base)
                for midi in event
            )
            for event in events
        )
    return tuple(tuple(brass.slide_fingerings(midi, instrument.harmonic_base) for midi in event) for event in events)


def _harmonica(instrument: Instrument, events: Events) -> tuple:
    return tuple(tuple(harmonica.harmonica_options(midi, "C", instrument.layout) for midi in event) for event in events)


def _percussion(instrument: Instrument, events: Events) -> tuple:
    return tuple(tuple(percussion.piece_for_gm_note(midi) for midi in event) for event in events)


def _voice(instrument: Instrument, events: Events) -> tuple:
    return _fit_each_note(instrument, events)


def _generic(instrument: Instrument, events: Events) -> tuple:
    return tuple(tuple(event) for event in events)


ALGORITHM_BY_FAMILY: dict[str, FamilyAlgorithm] = {
    "keyboard": _keyboard,
    "fretted": _fretted,
    "bowed": _bowed,
    "woodwind": _woodwind,
    "brass": _brass,
    "harmonica": _harmonica,
    "percussion": _percussion,
    "voice": _voice,
    "generic": _generic,
}


def play_events(instrument: Instrument, events: Events) -> tuple:
    """Corre el algoritmo de la familia del instrumento sobre los eventos."""
    return ALGORITHM_BY_FAMILY[instrument.family](instrument, events)
