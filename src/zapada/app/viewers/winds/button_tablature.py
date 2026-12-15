"""Button tablature: what the time lane of the bandoneon and the button accordion shows.

- Bandoneon: 4 rows, the right hand on top (opening and closing) and the left below, as the 2 keyboards of the
  instrument sit. Each note is the button number of its hand (the one of `data/layouts/bandoneon_142.toml`); the row
  tells the bellows, as in the "push/pull" tablature of the diatonic accordion (opening on top, closing below), with the
  green and violet of the viewer. There is no established button numbering for the bandoneon (Fiorio writes on a staff),
  so the layout's numbering is used.
- Button accordion: one row per row of buttons (the chromatic one is unisonoric, there is no bellows to tell) and the
  number of the button within its row, from 1 at the lowest.
- Piano accordion: the keys of the right hand on top (their note names, in the right hand color) and the left hand
  below in 3 rows, counterbass, bass and chords, each button with its name (C, CM, Am, G7, Bd), in the left hand color.
"""
from __future__ import annotations

import numpy as np

from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.viewers.time_lane import LaneNotes, LaneRow
from zapada.app.viewers.winds.approach_rings import RingTargets
from zapada.app.viewers.winds.fingering_diagrams import PanelContext, direction_color, stradella_label
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    PIANO_ACCORDION_VIEWER,
    BandoneonNote,
    FingeringLine,
    PianoAccordionNote,
)
from zapada.instruments import stradella
from zapada.instruments.bandoneon import DIRECTION_CLOSE, DIRECTION_OPEN, HANDS
from zapada.instruments.notes import format_note

BANDONEON_DIRECTIONS = (DIRECTION_OPEN, DIRECTION_CLOSE)
ARROWS = {DIRECTION_OPEN: "←→", DIRECTION_CLOSE: "→←"}


def bandoneon_row(note: BandoneonNote) -> int:
    """The row of a note: right hand (0 and 1) or left (2 and 3), opening and closing."""
    chosen = note.choice.chosen
    return HANDS.index(chosen.hand) * len(BANDONEON_DIRECTIONS) + BANDONEON_DIRECTIONS.index(chosen.direction)


def bandoneon_rows() -> tuple[LaneRow, ...]:
    hand_letters = {"right": translate("FingeringViewers", "R"), "left": translate("FingeringViewers", "L")}
    return tuple(LaneRow(f"{hand_letters[hand]} {ARROWS[direction]}", direction_color(direction).rgba(),
                         HANDS.index(hand))
                 for hand in HANDS for direction in BANDONEON_DIRECTIONS)


def piano_accordion_rows() -> tuple[LaneRow, ...]:
    """The right hand and the 3 kinds of bass button; the titles are short to fit the gutter of the lane."""
    right, left = theme.RIGHT_HAND.rgba(), theme.LEFT_HAND.rgba()
    return (LaneRow(translate("FingeringViewers", "R"), right, 0),
            # Short for counterbass, the row of buttons a major third above the bass.
            LaneRow(translate("FingeringViewers", "CB"), left, 1),
            LaneRow(translate("FingeringViewers", "Bass"), left, 1),
            LaneRow(translate("FingeringViewers", "Chord"), left, 1))


def piano_accordion_row(note: PianoAccordionNote) -> int:
    """The row of a note: the right hand (0), the counterbass (1), the bass (2) or a chord (3)."""
    if note.button is None:
        return 0
    if note.button.row == stradella.ROW_COUNTERBASS:
        return 1
    return 2 if note.button.row == stradella.ROW_BASS else 3


def piano_accordion_label(note: PianoAccordionNote) -> str:
    return format_note(note.shown) if note.button is None else stradella_label(note.button)


def piano_accordion_color(note: PianoAccordionNote) -> int:
    return (theme.RIGHT_HAND if note.button is None else theme.LEFT_HAND).rgba()


def piano_accordion_place(note: PianoAccordionNote) -> tuple:
    return ("right", note.shown) if note.button is None else (note.button.row, note.button.column)


def build_lane_notes(viewer: str, line: FingeringLine, context: PanelContext) -> LaneNotes:
    """The notes of the line (one bar per note, with every note of the chords) with their row, label and color."""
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
    elif viewer == PIANO_ACCORDION_VIEWER:
        rows = piano_accordion_rows()
        indexes = [piano_accordion_row(note) for note in notes]
        labels = [piano_accordion_label(note) for note in notes]
        colors = [piano_accordion_color(note) for note in notes]
    else:
        raise ValueError(f"the viewer {viewer!r} has no button tablature")
    return LaneNotes(rows, np.array(indexes, dtype=np.int32), line.note_starts, line.note_ends, tuple(labels),
                     tuple(colors))


def build_ring_targets(viewer: str, line: FingeringLine, context: PanelContext) -> RingTargets:
    """The buttons a ring approaches, by start: (hand, number) on the bandoneon (with the bellows color), (row,
    number) on the button accordion (with the part color) and ("right", pitch) or (row, column) on the piano accordion
    (with the color of the hand)."""
    notes = [note for step in line.steps for note in step.notes]
    if viewer == BANDONEON_VIEWER:
        places = [(note.choice.chosen.hand, note.choice.chosen.number) for note in notes]
        colors = [direction_color(note.choice.chosen.direction).rgba() for note in notes]
    elif viewer == BUTTON_ACCORDION_VIEWER:
        places = [(note.button.row, note.button.number) for note in notes]
        colors = [context.note_rgba] * len(notes)
    elif viewer == PIANO_ACCORDION_VIEWER:
        places = [piano_accordion_place(note) for note in notes]
        colors = [piano_accordion_color(note) for note in notes]
    else:
        raise ValueError(f"the viewer {viewer!r} has no rings")
    order = np.argsort(line.note_starts, kind="stable")
    return RingTargets(line.note_starts[order], tuple(places[index] for index in order),
                       tuple(colors[index] for index in order))
