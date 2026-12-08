"""Tablatura de botones (VIS-23, VIS-27): lo que muestra el carril de tiempo del bandoneón y del acordeón de botones.

- Bandoneón: 4 renglones, la mano derecha arriba (abriendo y cerrando) y la izquierda abajo, como están los 2 tableros
  del instrumento. Cada nota es el número de botón de su mano (el de `data/layouts/bandoneon_142.toml`); el renglón
  dice el fuelle, como en la tablatura del acordeón diatónico "push/pull" (arriba abriendo, abajo cerrando), con el
  verde y el violeta del visor. No hay una numeración de botones establecida para el bandoneón (la escritura de
  Fiorio es en pentagrama), así que se sigue la de la disposición.
- Acordeón de botones: un renglón por fila de botones (el cromático es unisonoro, no hay fuelle que distinguir) y el
  número del botón dentro de su fila, de 1 en el más grave.
"""
from __future__ import annotations

import numpy as np

from zapada.app.ui.live_text import translate
from zapada.app.viewers.time_lane import LaneNotes, LaneRow
from zapada.app.viewers.winds.approach_rings import RingTargets
from zapada.app.viewers.winds.fingering_diagrams import PanelContext, direction_color
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    BandoneonNote,
    FingeringLine,
)
from zapada.instruments.bandoneon import DIRECTION_CLOSE, DIRECTION_OPEN, HANDS

BANDONEON_DIRECTIONS = (DIRECTION_OPEN, DIRECTION_CLOSE)
ARROWS = {DIRECTION_OPEN: "←→", DIRECTION_CLOSE: "→←"}


def bandoneon_row(note: BandoneonNote) -> int:
    """El renglón de una nota: mano derecha (0 y 1) o izquierda (2 y 3), abriendo y cerrando."""
    chosen = note.choice.chosen
    return HANDS.index(chosen.hand) * len(BANDONEON_DIRECTIONS) + BANDONEON_DIRECTIONS.index(chosen.direction)


def bandoneon_rows() -> tuple[LaneRow, ...]:
    hand_letters = {"right": translate("FingeringViewers", "R"), "left": translate("FingeringViewers", "L")}
    return tuple(LaneRow(f"{hand_letters[hand]} {ARROWS[direction]}", direction_color(direction).rgba(),
                         HANDS.index(hand))
                 for hand in HANDS for direction in BANDONEON_DIRECTIONS)


def build_lane_notes(viewer: str, line: FingeringLine, context: PanelContext) -> LaneNotes:
    """Las notas de la línea (una barra por nota, con todas las de los acordes) con su renglón, rótulo y color."""
    notes = [note for step in line.steps for note in step.notes]
    if viewer == BANDONEON_VIEWER:
        rows = bandoneon_rows()
        indexes = [bandoneon_row(note) for note in notes]
        labels = [str(note.choice.chosen.number) for note in notes]
        colors = [direction_color(note.choice.chosen.direction).rgba() for note in notes]
    elif viewer == BUTTON_ACCORDION_VIEWER:
        rows = tuple(LaneRow(str(row), 0, 0) for row in range(1, context.row_count + 1))
        indexes = [note.button.row - 1 for note in notes]
        labels = [str(note.button.number) for note in notes]
        colors = [context.note_rgba] * len(notes)
    else:
        raise ValueError(f"el visor {viewer!r} no tiene tablatura de botones")
    return LaneNotes(rows, np.array(indexes, dtype=np.int32), line.note_starts, line.note_ends, tuple(labels),
                     tuple(colors))


def build_ring_targets(viewer: str, line: FingeringLine, context: PanelContext) -> RingTargets:
    """Los botones a los que se acerca un anillo, por orden de inicio: (mano, número) en el bandoneón (con el color
    del fuelle) y (fila, número) en el acordeón de botones (con el color de la parte)."""
    notes = [note for step in line.steps for note in step.notes]
    if viewer == BANDONEON_VIEWER:
        places = [(note.choice.chosen.hand, note.choice.chosen.number) for note in notes]
        colors = [direction_color(note.choice.chosen.direction).rgba() for note in notes]
    elif viewer == BUTTON_ACCORDION_VIEWER:
        places = [(note.button.row, note.button.number) for note in notes]
        colors = [context.note_rgba] * len(notes)
    else:
        raise ValueError(f"el visor {viewer!r} no tiene anillos")
    order = np.argsort(line.note_starts, kind="stable")
    return RingTargets(line.note_starts[order], tuple(places[index] for index in order),
                       tuple(colors[index] for index in order))
