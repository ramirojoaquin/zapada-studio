"""Bandoneón bisonoro de 142 voces (VIS-23): botón, mano y sentido del fuelle por nota, con camino de menor costo.

La disposición sale de data/layouts/bandoneon_142.toml (Caccia, CC BY 4.0). Costos: cambiar de sentido del fuelle 3.0,
cambiar de mano 1.0, y 0.01 extra por usar la izquierda (así la derecha gana los empates).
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
    """Un botón: nota que da al abrir el fuelle y nota que da al cerrarlo, en MIDI."""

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
    """Un botón con el sentido del fuelle en que da la nota."""

    hand: str
    number: int
    direction: str


@dataclass(frozen=True)
class BandoneonChoice:
    """Elección para una nota: la sugerida y las alternativas del mismo sentido y del otro."""

    midi: int
    chosen: Candidate
    same_direction: tuple[Candidate, ...]
    other_direction: tuple[Candidate, ...]


@lru_cache(maxsize=1)
def load_layout() -> tuple[Button, ...]:
    """Los 71 botones (38 a la derecha, 33 a la izquierda) de la disposición de 142 voces."""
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
    """Otros botones que dan la nota, ordenados por el costo local que sumarían, separados por sentido."""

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
    """Elige botón, mano y sentido para cada nota de una secuencia, con el camino de menor costo.

    Lanza ValueError si una nota no existe en la disposición (las 142 voces, sin bisonoros inventados).
    """
    if not midis:
        return ()
    buttons = load_layout()
    candidates = []
    for midi in midis:
        options = _candidates_for(midi, buttons)
        if not options:
            raise ValueError(f"la nota {format_note(midi)} no existe en el bandoneón de 142 voces")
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

