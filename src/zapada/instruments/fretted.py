"""Fretted strings (VIS-11): string and fret per note with Viterbi and playability costs. Pure logic.

An event (chord or single note) is a group of notes that sound together. Each state is an assignment of string and
fret to those notes, without repeated strings. Between events the cost measures how much the hand moves. The
alternatives of each note are the other possible positions, sorted by how much they worsen the path.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product

from zapada.instruments.viterbi import cheapest_path

MAX_COMFORTABLE_STRETCH = 3  # frets the hand spans within a chord without effort
STRETCH_COST = 2.0  # per fret of stretch above MAX_COMFORTABLE_STRETCH, within an event
FRET_COST = 0.15  # per fret, prefers the low position
OPEN_STRING_COST = 0.2  # open string or on the barre
POSITION_CHANGE_COST = 0.8  # per fret of change of the hand's center between events
FREE_POSITION_CHANGE = 2  # changes of up to this many frets cost nothing
BEAM_WIDTH = 64  # states per event that survive (pruned by the event's own cost)
SUGGESTION_ALTERNATIVES = 3
HAND_SPAN_FRETS = 3  # one finger per fret: from finger 1 to 4 there are 3 frets


@dataclass(frozen=True)
class StringPosition:
    """String (index in the tuning, sheet order) and absolute fret. open = open string or on the barre."""

    string: int
    fret: int
    open: bool


@dataclass(frozen=True)
class NoteFingering:
    """Suggested position for a note and the other possible positions, from best to worst."""

    midi: int
    position: StringPosition
    alternatives: tuple[StringPosition, ...]


def candidate_positions(midi: int, tuning: tuple[int, ...], max_fret: int, capo: int = 0) -> tuple[StringPosition, ...]:
    """All the strings and frets that sound that note. With a capo, the capo acts as the open string."""
    positions = []
    for string_index, open_midi in enumerate(tuning):
        relative = midi - (open_midi + capo)
        if relative < 0:
            continue
        if relative == 0:
            positions.append(StringPosition(string=string_index, fret=capo, open=True))
        elif capo + relative <= max_fret:
            positions.append(StringPosition(string=string_index, fret=capo + relative, open=False))
    return tuple(positions)


def prefer_zone(positions: tuple[StringPosition, ...], zone: tuple[int, int] | None) -> tuple[StringPosition, ...]:
    """The positions within the chosen zone of the neck (frets of `zone`, with the open strings), or all of them if none
    fits or there is no zone."""
    if zone is None:
        return positions
    inside = tuple(position for position in positions if position.open or zone[0] <= position.fret <= zone[1])
    return inside or positions


def _event_cost(positions: tuple[StringPosition, ...]) -> float:
    """Cost of playing those positions together: frets, open strings and hand stretch."""
    cost = 0.0
    fretted = []
    for position in positions:
        if position.open:
            cost += OPEN_STRING_COST
        else:
            cost += FRET_COST * position.fret
            fretted.append(position.fret)
    if len(fretted) > 1:
        span = max(fretted) - min(fretted)
        cost += STRETCH_COST * max(0, span - MAX_COMFORTABLE_STRETCH)
    return cost


def _hand_center(positions: tuple[StringPosition, ...]) -> float | None:
    """Center of the hand in an event: the mean fret of the fretted notes. None if everything is open."""
    fretted = [position.fret for position in positions if not position.open]
    return sum(fretted) / len(fretted) if fretted else None


def _transition_cost(previous: tuple[StringPosition, ...], current: tuple[StringPosition, ...]) -> float:
    previous_center = _hand_center(previous)
    current_center = _hand_center(current)
    if previous_center is None or current_center is None:
        return 0.0
    move = abs(current_center - previous_center)
    return POSITION_CHANGE_COST * max(0.0, move - FREE_POSITION_CHANGE)


def _event_states(candidates: list[tuple[StringPosition, ...]]) -> list[tuple[StringPosition, ...]]:
    """Valid assignments of the event (one string per note), with beam pruning by own cost."""
    states = []
    for combination in product(*candidates):
        strings = [position.string for position in combination]
        if len(set(strings)) == len(strings):
            states.append(combination)
    states.sort(key=_event_cost)
    return states[:BEAM_WIDTH]


def _alternatives_for_note(
    chosen: tuple[StringPosition, ...],
    note_index: int,
    candidates: tuple[StringPosition, ...],
    previous: tuple[StringPosition, ...] | None,
    following: tuple[StringPosition, ...] | None,
) -> tuple[StringPosition, ...]:
    """Other positions of the same note, without repeated strings, sorted by the local cost they add."""
    used_strings = {position.string for index, position in enumerate(chosen) if index != note_index}

    def local_cost(event: tuple[StringPosition, ...]) -> float:
        cost = _event_cost(event)
        if previous is not None:
            cost += _transition_cost(previous, event)
        if following is not None:
            cost += _transition_cost(event, following)
        return cost

    options = []
    for position in candidates:
        if position == chosen[note_index] or position.string in used_strings:
            continue
        event = (*chosen[:note_index], position, *chosen[note_index + 1:])
        options.append((local_cost(event), position))
    options.sort(key=lambda option: option[0])
    return tuple(position for _, position in options[:SUGGESTION_ALTERNATIVES])


def assign_frets(
    groups: list[list[int]] | tuple[tuple[int, ...], ...],
    tuning: tuple[int, ...],
    max_fret: int,
    capo: int = 0,
    zone: tuple[int, int] | None = None,
) -> tuple[tuple[NoteFingering, ...], ...]:
    """Assigns string and fret to each note of each event (list of MIDI notes that sound together) with the lowest-cost
    path.

    tuning: sounding notes of the strings, in sheet order. max_fret: last fret. capo: fret of the capo.
    zone: frets (from, to) where the fingering is preferably built (the viewer's Position), None is automatic.
    Raises ValueError if a note cannot be played on that instrument.
    """
    if not groups:
        return ()
    event_candidates = []
    for group in groups:
        candidates = []
        for midi in group:
            options = prefer_zone(candidate_positions(midi, tuning, max_fret, capo), zone)
            if not options:
                raise ValueError(f"nota {midi} fuera del mástil de este instrumento")
            candidates.append(options)
        event_candidates.append(candidates)
    event_states = [_event_states(candidates) for candidates in event_candidates]
    chosen_indexes = cheapest_path(event_states, _event_cost, _transition_cost)
    chosen = [event_states[index][chosen_indexes[index]] for index in range(len(event_states))]

    result = []
    for event_index, group in enumerate(groups):
        previous = chosen[event_index - 1] if event_index > 0 else None
        following = chosen[event_index + 1] if event_index + 1 < len(chosen) else None
        notes = []
        for note_index, midi in enumerate(group):
            alternatives = _alternatives_for_note(
                chosen[event_index], note_index, tuple(event_candidates[event_index][note_index]), previous, following
            )
            notes.append(NoteFingering(midi=midi, position=chosen[event_index][note_index], alternatives=alternatives))
        result.append(tuple(notes))
    return tuple(result)


def hand_positions(events: Sequence[Sequence[StringPosition]]) -> list[int]:
    """Fret of finger 1 in each event (0 before the first fretted note). A chord rests the hand on its lowest fretted
    note. A single note leaves the hand where it is if it fits within its 4 frets; otherwise it moves it just enough:
    down to the note (finger 1) or up until the note falls on finger 4."""
    position = 0
    positions = []
    for event in events:
        fretted = [place.fret for place in event if not place.open]
        if len(fretted) > 1:
            position = min(fretted)
        elif fretted:
            fret = fretted[0]
            if not position or fret < position or fret > position + HAND_SPAN_FRETS:
                position = min(fret, max(1, fret - HAND_SPAN_FRETS))
        positions.append(position)
    return positions


def finger_for(place: StringPosition, hand_position: int) -> int:
    """Left-hand finger (1 to 4, one finger per fret from the hand position); 0 for open."""
    if place.open:
        return 0
    return max(1, min(HAND_SPAN_FRETS + 1, place.fret - hand_position + 1))


def event_fingers(places: Sequence[StringPosition], hand_position: int) -> list[int]:
    """Fingers of an event: one finger per fret and, if 2 fretted notes ask for the same finger, the one on the higher
    string moves to the next free finger (open A minor: 2, 3 and 1; D: 1, 3 and 2). With more than 4 fretted notes
    finger 1 barres at the lowest fret (F: 1 across the 3 strings of fret 1)."""
    fingers = [finger_for(place, hand_position) for place in places]
    fretted = [index for index, place in enumerate(places) if not place.open]
    is_barre = len(fretted) > HAND_SPAN_FRETS + 1
    lowest = min((places[index].fret for index in fretted), default=0)
    used: set[int] = set()
    for index in sorted(fretted, key=lambda index: (places[index].fret, places[index].string)):
        if is_barre and places[index].fret == lowest:
            fingers[index] = 1
        elif fingers[index] in used:
            fingers[index] = next((finger for finger in range(fingers[index] + 1, HAND_SPAN_FRETS + 2)
                                   if finger not in used), fingers[index])
        used.add(fingers[index])
    return fingers
