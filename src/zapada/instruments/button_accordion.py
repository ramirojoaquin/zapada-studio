"""Acordeón de botones cromático, mano derecha (VIS-27): botón por nota con camino de menor costo (Viterbi).

Disposición (fuentes: Dan Lindgren, "Piano Accordion vs. Chromatic Button Accordion", citado por Wikipedia,
https://en.wikipedia.org/wiki/Chromatic_button_accordion; Nydana, "CBA-C vs. CBA-B", https://nydana.se/accordion.html;
Ian Henry, "keyboardion", https://ianthehenry.com/posts/keyboardion/): los botones se alinean en columnas que suben
por terceras menores (+3 semitonos) y cada fila vecina está un semitono más arriba o más abajo, así que 3 filas
juntas dan la escala cromática completa y cada nota está en 1 solo botón. Un acordeón de 5 filas repite las filas 1 y
2 en las filas 4 y 5 (una columna más arriba) para tener 2 botones en esas notas. Sistema C: en la columna
que sube desde Si3 las filas 1, 2 y 3 son Si, Do y Do#. Sistema B: el orden de las filas es el inverso (3, 2 y 1 son
Si, Do y Do#). Qué fila lleva qué nota no está confirmado contra la tabla de un fabricante (musician_review). El rango
(Fa3 a La#6) es aproximado, como el de la ficha.

Numeración de la tablatura: dentro de cada fila, de 1 en la nota más grave a N en la más aguda. No hay una
numeración establecida para el acordeón cromático (las tablaturas numéricas existentes son del diatónico, CADB);
esta es la de Zapada Studio y se dibuja siempre junto con el número de fila.

Costo: la distancia entre botones en la mano (fila y altura en unidades de separación entre botones), sin penalizar la
primera nota. Lógica pura, sin interfaz.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache

from zapada.instruments.viterbi import cheapest_path

SYSTEM_C = "C"
SYSTEM_B = "B"
SYSTEMS = (SYSTEM_C, SYSTEM_B)
ROW_COUNTS = (3, 5)
DEFAULT_SYSTEM = SYSTEM_C
DEFAULT_ROW_COUNT = 5
LOWEST_MIDI = 53
HIGHEST_MIDI = 94
COLUMN_SEMITONES = 3
# Semitonos que suma cada fila sobre la nota base de su columna (la fila 4 y la 5 repiten la 1 y la 2, una columna
# más arriba).
ROW_OFFSETS = {SYSTEM_C: (0, 1, 2, 3, 4), SYSTEM_B: (2, 1, 0, 5, 4)}
ROW_SPACING = 1.0
FIRST_COLUMN = -1


@dataclass(frozen=True)
class AccordionButton:
    """Un botón: fila (1 a 5), número dentro de la fila (1 el más grave), nota MIDI y posición dibujada (x por fila,
    y hacia arriba por altura, en separaciones entre botones)."""

    row: int
    number: int
    midi: int
    x: float
    y: float


@cache
def load_buttons(system: str, row_count: int) -> tuple[AccordionButton, ...]:
    """Los botones de un sistema (C o B) de 3 o 5 filas, por fila y de grave a agudo."""
    if system not in SYSTEMS:
        raise ValueError(f"sistema de acordeón desconocido: {system!r}")
    if row_count not in ROW_COUNTS:
        raise ValueError(f"filas de acordeón no válidas: {row_count}")
    buttons = []
    for row in range(1, row_count + 1):
        offset = ROW_OFFSETS[system][row - 1]
        midis = (LOWEST_MIDI + COLUMN_SEMITONES * column + offset for column in range(FIRST_COLUMN, 20))
        in_range = [midi for midi in midis if LOWEST_MIDI <= midi <= HIGHEST_MIDI]
        for number, midi in enumerate(in_range, start=1):
            buttons.append(AccordionButton(row, number, midi, (row - 1) * ROW_SPACING, midi / COLUMN_SEMITONES))
    return tuple(buttons)



def buttons_for(system: str, row_count: int, midi: int) -> tuple[AccordionButton, ...]:
    """Todos los botones que dan una nota (1 en 3 filas; 1 o 2 en 5)."""
    return tuple(button for button in load_buttons(system, row_count) if button.midi == midi)


def hand_distance(first: AccordionButton, second: AccordionButton) -> float:
    return math.hypot(first.x - second.x, first.y - second.y)


def assign_buttons(midis: list[int] | tuple[int, ...], system: str = DEFAULT_SYSTEM,
                   row_count: int = DEFAULT_ROW_COUNT) -> tuple[tuple[AccordionButton, tuple[AccordionButton, ...]],
                                                                ...]:
    """Para cada nota de una secuencia, (el botón elegido, los otros botones que dan la nota), con el camino de menor
    distancia de mano. Lanza ValueError si una nota no existe en el instrumento."""
    states = []
    for midi in midis:
        options = buttons_for(system, row_count, midi)
        if not options:
            raise ValueError(f"la nota {midi} no existe en el acordeón de botones")
        states.append(options)
    chosen = cheapest_path(states, lambda button: 0.0, hand_distance)
    return tuple((options[index], tuple(button for button in options if button is not options[index]))
                 for options, index in zip(states, chosen, strict=True))
