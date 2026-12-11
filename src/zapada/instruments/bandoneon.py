"""Bisonoric 142-voice bandoneon (VIS-23): button, hand and bellows direction per note, with a lowest-cost path.

The layout comes from data/layouts/bandoneon_142.toml (Caccia, CC BY 4.0). Costs: changing bellows direction 3.0,
changing hand 1.0, and 0.01 extra for using the left hand (so the right hand wins ties).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file
from zapada.instruments.notes import format_note, parse_note

CHANGE_DIRECTION_COST = 3.0
CHANGE_HAND_COST = 1.0
LEFT_HAND_COST = 0.01
DIRECTION_OPEN = "open"
DIRECTION_CLOSE = "close"
HANDS = ("right", "left")
LAYOUT_FILE = "layouts/bandoneon_142.toml"


@dataclass(frozen=True)
class Button:
    """A button: the note it gives when the bellows open and the note it gives when they close, in MIDI."""

    hand: str
    number: int
    open_midi: int
    close_midi: int
    x: int
    y: int
    column: int
    row: int

    def midi_for(self, direction: str) -> int:
        return self.open_midi if direction == DIRECTION_OPEN else self.close_midi


@dataclass(frozen=True)
class Candidate:
    """A button with the bellows direction in which it gives the note."""

    hand: str
    number: int
    direction: str


@dataclass(frozen=True)
class BandoneonChoice:
    """Choice for a note: the suggested one and the alternatives in the same direction and in the other."""

    midi: int
    chosen: Candidate
    same_direction: tuple[Candidate, ...]
    other_direction: tuple[Candidate, ...]


@lru_cache(maxsize=1)
def load_layout() -> tuple[Button, ...]:
    """The 71 buttons (38 on the right, 33 on the left) of the 142-voice layout."""
    table = read_data_file(LAYOUT_FILE)
    return tuple(
        Button(
            hand=entry["hand"],
            number=entry["number"],
            open_midi=parse_note(entry["open"]),
            close_midi=parse_note(entry["close"]),
            x=entry["x"],
            y=entry["y"],
            column=entry["column"],
            row=entry["row"],
        )
        for entry in table["button"]
    )


def _candidates_for(midi: int, buttons: tuple[Button, ...]) -> list[Candidate]:
    return [
        Candidate(hand=button.hand, number=button.number, direction=direction)
        for button in buttons
        for direction in (DIRECTION_OPEN, DIRECTION_CLOSE)
        if button.midi_for(direction) == midi
    ]


def _step_cost(previous: Candidate, current: Candidate) -> float:
    cost = 0.0
    if current.direction != previous.direction:
        cost += CHANGE_DIRECTION_COST
    if current.hand != previous.hand:
        cost += CHANGE_HAND_COST
    if current.hand == "left":
        cost += LEFT_HAND_COST
    return cost


def _alternatives(
    midi: int,
    chosen: Candidate,
    candidates: list[Candidate],
    previous: Candidate | None,
    following: Candidate | None,
) -> tuple[list[Candidate], list[Candidate]]:
    """Other buttons that give the note, sorted by the local cost they would add, separated by direction."""

    def local_cost(candidate: Candidate) -> float:
        cost = _step_cost(previous, candidate) if previous is not None else 0.0
        cost += _step_cost(candidate, following) if following is not None else 0.0
        return cost

    others = [candidate for candidate in candidates if candidate != chosen]
    others.sort(key=local_cost)
    same = [candidate for candidate in others if candidate.direction == chosen.direction]
    other = [candidate for candidate in others if candidate.direction != chosen.direction]
    return same, other


def assign_bandoneon(midis: list[int] | tuple[int, ...]) -> tuple[BandoneonChoice, ...]:
    """Chooses button, hand and direction for each note of a sequence, with the lowest-cost path.

    Raises ValueError if a note does not exist in the layout (the 142 voices, no invented bisonoric buttons).
    """
    if not midis:
        return ()
    buttons = load_layout()
    candidates = []
    for midi in midis:
        options = _candidates_for(midi, buttons)
        if not options:
            raise ValueError(f"the note {format_note(midi)} does not exist on the 142-voice bandoneon")
        candidates.append(options)

    best = [{candidate: (0.0, None) for candidate in candidates[0]}]
    for index in range(1, len(midis)):
        layer = {}
        for candidate in candidates[index]:
            layer[candidate] = min(
                (
                    (cost + _step_cost(previous, candidate), previous)
                    for previous, (cost, _) in best[-1].items()
                ),
                key=lambda option: option[0],
            )
        best.append(layer)

    path = [min(best[-1], key=lambda candidate: best[-1][candidate][0])]
    for index in range(len(midis) - 1, 0, -1):
        path.append(best[index][path[-1]][1])
    path.reverse()

    choices = []
    for index, midi in enumerate(midis):
        previous = path[index - 1] if index > 0 else None
        following = path[index + 1] if index + 1 < len(path) else None
        same, other = _alternatives(midi, path[index], candidates[index], previous, following)
        choices.append(BandoneonChoice(midi=midi, chosen=path[index], same_direction=tuple(same),
                                       other_direction=tuple(other)))
    return tuple(choices)

