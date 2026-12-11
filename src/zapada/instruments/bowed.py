"""Bowed strings (VIS-19): hand position and finger for each note. Pure logic.

Semitone model: in 1st position the 1st, 2nd, 3rd and 4th fingers fall 2, 4, 5 and 7 semitones from the open string
(the G scale on the G string, the guide tapes), and each finger also a half step lower or higher (`FINGER_REACH`),
like the C natural on the A string. Each position moves the hand up two semitones. It is an approximation of
playability; to be reviewed with a musician.

The choice is a lowest-cost path over the whole melody (dynamic programming, like fretted strings): each note has
its possible positions, and the cost adds the use of each position, the hand's position change and the string
change. An open string does not move the hand, so it does not count for the position change.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from zapada.instruments.viterbi import cheapest_path

FINGER_SEMITONES = {1: 2, 2: 4, 3: 5, 4: 7}
# Each finger also rests a half step lower or higher than its tape (the 2nd "low" for the C on the A string, the 3rd
# "high" for the G# on the D string): semitones each finger reaches in 1st position.
FINGER_REACH = {1: (1, 2), 2: (3, 4), 3: (5, 6), 4: (7,)}
POSITIONS = (1, 2, 3, 4, 5, 6, 7)
POSITION_SHIFT_SEMITONES = 2
STRING_CHANGE_COST = 0.5
POSITION_CHANGE_COST = 1.0
POSITION_USE_COST = 0.1


@dataclass(frozen=True)
class BowedPosition:
    """String (index in the sheet), position (0 = open) and finger (0 = open)."""

    string: int
    position: int
    finger: int

    @property
    def open(self) -> bool:
        return self.finger == 0


def bowed_options(midi: int, open_strings: Sequence[int]) -> tuple[BowedPosition, ...]:
    """All the combinations of string, position and finger that give the note."""
    options = []
    for string_index, open_midi in enumerate(open_strings):
        offset = midi - open_midi
        if offset == 0:
            options.append(BowedPosition(string=string_index, position=0, finger=0))
            continue
        if offset < 0:
            continue
        for position in POSITIONS:
            for finger, reach in FINGER_REACH.items():
                if offset - POSITION_SHIFT_SEMITONES * (position - 1) in reach:
                    options.append(BowedPosition(string=string_index, position=position, finger=finger))
    return tuple(options)


def highest_bowed_note(open_strings: Sequence[int]) -> int:
    """The highest note the model gives: finger 4 in the last position of the highest string."""
    return max(open_strings) + FINGER_SEMITONES[4] + POSITION_SHIFT_SEMITONES * (POSITIONS[-1] - 1)


def _event_cost(option: BowedPosition) -> float:
    return 0.0 if option.open else POSITION_USE_COST * option.position


def _transition_cost(previous: BowedPosition, current: BowedPosition) -> float:
    cost = 0.0
    if not previous.open and not current.open:
        cost += POSITION_CHANGE_COST * abs(current.position - previous.position)
    if current.string != previous.string:
        cost += STRING_CHANGE_COST
    return cost


def assign_bowed(midis: Sequence[int], open_strings: Sequence[int],
                 fixed_position: int = 0) -> tuple[tuple[BowedPosition, ...], ...]:
    """For each note, the possible positions in order: the first one is the one chosen by the lowest-cost path.

    The rest are alternatives, sorted by what they cost from the previous chosen note. With `fixed_position` (the
    viewer's Position) only that position and the open strings are chosen, except for the notes that do not fit there.
    Raises ValueError if a note cannot be played on those strings.
    """
    states = []
    for midi in midis:
        options = bowed_options(midi, open_strings)
        if fixed_position:
            options = tuple(option for option in options
                            if option.open or option.position == fixed_position) or options
        if not options:
            raise ValueError(f"la nota {midi} no se puede tocar en estas cuerdas al aire {tuple(open_strings)}")
        states.append(options)
    if not states:
        return ()
    chosen_indexes = cheapest_path(states, _event_cost, _transition_cost)
    result = []
    previous: BowedPosition | None = None
    for options, chosen_index in zip(states, chosen_indexes, strict=True):
        chosen = options[chosen_index]
        others = [option for index, option in enumerate(options) if index != chosen_index]
        others.sort(key=lambda option: _local_cost(option, previous))
        result.append((chosen, *others))
        previous = chosen
    return tuple(result)


def _local_cost(option: BowedPosition, previous: BowedPosition | None) -> float:
    cost = _event_cost(option)
    if previous is not None:
        cost += _transition_cost(previous, option)
    return cost
