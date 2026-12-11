"""Suggested piano fingering (COMP-10): one finger from 1 (thumb) to 5 (pinky) per note and per hand, with the
lowest-cost path (the Viterbi of `viterbi.py`, the same as for the strings). Own algorithm; pianoplayer (MIT) was
only a reference for which costs are worth measuring. Pure logic, no Qt.

Each event is a chord (or a note) of one hand; its states are the assignments of distinct fingers that respect the
hand's order (in the right hand the finger goes up with the pitch; in the left it goes down). The left hand is
computed mirrored (negative pitch), so a single model serves both. The costs that weigh:

- stretch: the separation between fingers that exceeds what is comfortable (`MAX_SPAN`) and the one that moves away
  from rest;
- thumb crossing: passing the thumb under (or a finger over) costs, less from the 3 and the 4;
- thumb (and a little the pinky) on black keys;
- position change: a jump bigger than the finger reaches, or repeating a finger on different pitches;
- weak fingers (4 and 5) and movement that does not follow the natural order of the fingers."""
from __future__ import annotations

from functools import cache
from itertools import combinations

import numpy as np

from zapada.instruments.viterbi import cheapest_path

HAND_RIGHT = 1
HAND_LEFT = 2
CHORD_WINDOW_SECONDS = 0.05
# With a rest longer than this the hand resets: the position change costs almost nothing.
FREE_HAND_GAP_SECONDS = 0.6
FREE_HAND_FACTOR = 0.3
FINGERS = (1, 2, 3, 4, 5)
BLACK_KEY_REMAINDERS = frozenset({1, 3, 6, 8, 10})
# Maximum comfortable separation in semitones between two fingers (the lower-numbered, the higher-numbered).
MAX_SPAN = {(1, 2): 5, (1, 3): 7, (1, 4): 9, (1, 5): 12, (2, 3): 4, (2, 4): 6, (2, 5): 8, (3, 4): 3, (3, 5): 5,
            (4, 5): 4}
REST_FRACTION = 0.6  # the rest separation is this fraction of the maximum
OVER_STRETCH_COST = 3.0
REST_DEVIATION_COST = 0.25
FINGER_WEAKNESS = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.2, 5: 0.3}
THUMB_ON_BLACK_COST = 1.5
FIFTH_ON_BLACK_COST = 0.3
CROSSING_COST = {2: 2.5, 3: 0.8, 4: 2.0, 5: 3.0}  # by the finger it crosses from (the 3 is the most comfortable)
CROSSING_LONG_STEP = 5
CROSSING_LONG_COST = 0.8
IMPOSSIBLE_MOVE_COST = 8.0
SAME_FINGER_MOVE_COST = 3.0
SAME_FINGER_STEP_COST = 1.5
REPEATED_NOTE_SAME_FINGER_COST = 0.5
REPEATED_NOTE_OTHER_FINGER_COST = 1.0
RELOCATION_LIMIT = 5.0
SKIPPED_FINGER_COST = 0.5
SKIP_STEP_LIMIT = 3
MAX_HAND_NOTES = 5


def _span_limit(first: int, second: int) -> int:
    return MAX_SPAN[(min(first, second), max(first, second))]


def is_black_pitch(pitch: int) -> bool:
    return pitch % 12 in BLACK_KEY_REMAINDERS


def _build_event_cost(mirrored: tuple[int, ...], fingers: tuple[int, ...], sign: int) -> float:
    """Cost of playing a chord with those fingers: stretch, rest, weak fingers and black keys."""
    cost = 0.0
    for finger, pitch in zip(fingers, mirrored, strict=True):
        cost += FINGER_WEAKNESS[finger]
        if is_black_pitch(sign * pitch):
            cost += THUMB_ON_BLACK_COST if finger == 1 else (FIFTH_ON_BLACK_COST if finger == 5 else 0.0)
    for index in range(len(fingers) - 1):
        span = mirrored[index + 1] - mirrored[index]
        limit = _span_limit(fingers[index], fingers[index + 1])
        cost += max(0, span - limit) * OVER_STRETCH_COST
        cost += REST_DEVIATION_COST * abs(span - limit * REST_FRACTION)
    return cost


event_cost_of = cache(_build_event_cost)


@cache
def move_cost(first_finger: int, second_finger: int, distance: int) -> float:
    """Cost of going from one finger to the other when the pitch moves `distance` semitones (in the mirrored space:
    positive is toward where the finger numbers grow)."""
    steps = abs(distance)
    if distance == 0:
        return REPEATED_NOTE_SAME_FINGER_COST if first_finger == second_finger else REPEATED_NOTE_OTHER_FINGER_COST
    finger_distance = second_finger - first_finger
    if finger_distance == 0:
        return SAME_FINGER_STEP_COST if steps == 1 else SAME_FINGER_MOVE_COST + 0.3 * min(steps - 2, 6)
    if finger_distance * distance > 0:
        limit = _span_limit(first_finger, second_finger)
        cost = min(float(steps - limit), RELOCATION_LIMIT) if steps > limit else 0.0
        if steps < abs(finger_distance):
            cost += 0.7 * (abs(finger_distance) - steps)
        if steps <= SKIP_STEP_LIMIT and abs(finger_distance) > 1:
            cost += SKIPPED_FINGER_COST * (abs(finger_distance) - 1)
        return cost
    is_thumb_under = distance > 0 and second_finger == 1
    is_over_thumb = distance < 0 and first_finger == 1
    if not (is_thumb_under or is_over_thumb):
        return IMPOSSIBLE_MOVE_COST
    cost = CROSSING_COST[first_finger if is_thumb_under else second_finger]
    return cost + CROSSING_LONG_COST * max(0, steps - CROSSING_LONG_STEP)


# A state: mirrored pitches of the chord (low to high), its fingers (in the same order), the hand's sign and the rest
# that precedes it.
type State = tuple[tuple[int, ...], tuple[int, ...], int, float]


def _state_event_cost(state: State) -> float:
    return event_cost_of(state[0], state[1], state[2])


def _state_transition_cost(previous: State, current: State) -> float:
    distance = max(-24, min(24, current[0][-1] - previous[0][-1]))
    cost = move_cost(previous[1][-1], current[1][-1], distance)
    return cost * FREE_HAND_FACTOR if current[3] >= FREE_HAND_GAP_SECONDS else cost


def _chord_groups(starts: np.ndarray) -> list[list[int]]:
    """Positions grouped into chords: the notes that start together, within CHORD_WINDOW_SECONDS."""
    groups: list[list[int]] = []
    group_start = 0.0
    for position in range(len(starts)):
        start = float(starts[position])
        if groups and start - group_start <= CHORD_WINDOW_SECONDS:
            groups[-1].append(position)
        else:
            groups.append([position])
            group_start = start
    return groups


def _hand_fingering(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, sign: int) -> np.ndarray:
    """Fingers of a hand's notes (sorted by start)."""
    fingers = np.zeros(len(starts), dtype=np.int8)
    event_positions: list[dict[int, list[int]]] = []
    event_states: list[list[State]] = []
    previous_end = -1e9
    for group in _chord_groups(starts):
        by_pitch: dict[int, list[int]] = {}
        for position in group:
            by_pitch.setdefault(sign * int(pitches[position]), []).append(position)
        group_end = max(float(ends[position]) for position in group)
        if len(by_pitch) <= MAX_HAND_NOTES:
            mirrored = tuple(sorted(by_pitch))
            gap = float(starts[group[0]]) - previous_end
            event_positions.append(by_pitch)
            event_states.append([(mirrored, assignment, sign, gap)
                                 for assignment in combinations(FINGERS, len(mirrored))])
        previous_end = max(previous_end, group_end)
    chosen = cheapest_path(event_states, _state_event_cost, _state_transition_cost)
    for by_pitch, states, choice in zip(event_positions, event_states, chosen, strict=True):
        mirrored, assignment, _sign, _gap = states[choice]
        for mirrored_pitch, finger in zip(mirrored, assignment, strict=True):
            for position in by_pitch[mirrored_pitch]:
                fingers[position] = finger
    return fingers


def suggest_fingering(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, hands: np.ndarray) -> np.ndarray:
    """Finger (1 to 5) of each note, in the same order as the arrays; 0 if the note has no hand or is in a chord of more
    than five pitches (it is not fingered). The arrays come sorted by start, like those of the note index."""
    fingers = np.zeros(len(starts), dtype=np.int8)
    for code, sign in ((HAND_RIGHT, 1), (HAND_LEFT, -1)):
        positions = np.flatnonzero(hands == code)
        if len(positions):
            fingers[positions] = _hand_fingering(starts[positions], ends[positions], pitches[positions], sign)
    return fingers
