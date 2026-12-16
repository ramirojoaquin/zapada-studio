"""Beats and downbeats from the frame activations of a beat tracker, decoded with a bar pointer model.

Beat This gives, per frame of 20 ms, how likely a beat and a downbeat are. Peak picking (its own minimal
post-processing) takes every peak above one half: in a syncopated groove it also takes the accents that anticipate
the beat, in a busy stretch the off-beats, and the downbeats it marks come and go, so the bars it implies hold 1 to 7
beats. Here the activations are decoded instead with one hidden Markov model of the whole song (the bar pointer of
Krebs, Boeck and Widmer, "An efficient state-space model for joint tempo and meter tracking", ISMIR 2015, with the
downbeat observation of Boeck, Krebs and Widmer, "Joint beat and downbeat tracking with recurrent neural networks",
ISMIR 2016, as madmom's `DBNDownBeatTrackingProcessor` does; our own NumPy implementation):

- a state is a beat of a bar (the meter and which beat), a tempo (the beat length in frames) and the frame inside the
  beat; the pointer advances one frame per frame, so a beat can only come one beat length after the previous one;
- the tempo may change only from one beat to the next, with a probability that falls exponentially with the relative
  change (`TEMPO_CHANGE_LAMBDA`): gradual rubato and a real change of tempo cost little, a beat in the middle of the
  grid (a syncopated accent, an off-beat) costs a lot, and a missing beat is filled by the grid;
- the meter may change only from one bar to the next, with a very low probability (`METER_CHANGE_PROBABILITY`): the
  meter of a stretch is the one its downbeat activations support, and it changes only when several bars in a row
  support another one; the phase of the bar cannot jump, so a bar is never shortened by a stray downbeat;
- the first frame of each beat observes the downbeat activation (first beat of the bar) or the beat activation without
  the downbeat one (the other beats); every other frame, the absence of a beat (spread over `OBSERVATION_LAMBDA` - 1
  shares, as in madmom). Each frame takes the highest activation within `PEAK_REACH` frames, because a Beat This peak
  is 1 to 3 frames wide: otherwise the frames next to a wide peak would count as a missed beat and a path at half the
  tempo, with fewer beats, would win.

Viterbi gives the most likely path; each beat then moves to the highest activation within `PEAK_REACH` frames, if there
is a peak there. A 4.6 minute song takes about 1.6 s on one CPU core. Without Qt or torch: the beats engine and the
measuring scripts import it.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

FRAMES_PER_SECOND = 50  # Beat This
MIN_BEATS_PER_MINUTE = 55.0
MAX_BEATS_PER_MINUTE = 215.0
METERS = (3, 4)  # beats per bar the model knows: 2/4 reads as 4/4 (2 bars in 1), 6/8 as 3 or 4 beats
TEMPO_CHANGE_LAMBDA = 50.0
METER_CHANGE_PROBABILITY = 1e-6
PEAK_REACH = 1  # frames on each side: a Beat This peak is 1 to 3 frames wide
OBSERVATION_LAMBDA = 16  # the absence of a beat is spread over this many shares, as in madmom
ACTIVATION_FLOOR = 1e-5  # no observation is impossible
ACTIVITY_THRESHOLD = 0.5  # the song's beat runs from its first to its last frame with a beat this likely


@dataclass(frozen=True)
class DecodedBeats:
    """Beats in seconds, ascending, and which of them start a bar."""

    beats: list[float]
    downbeats: list[float]


@dataclass(frozen=True)
class _BarModel:
    intervals: np.ndarray  # beat length in frames of each tempo
    slot_meters: np.ndarray  # meter of each beat slot
    slot_beats: np.ndarray  # beat of the bar of each slot, 0 is the downbeat
    predecessors: np.ndarray  # (slot, k): the slots whose last frame can go into the first frame of this one
    predecessor_costs: np.ndarray  # (slot, k): log probability of that move, -inf to pad
    tempo_transitions: np.ndarray  # (from tempo, to tempo): log probability
    is_valid: np.ndarray  # (tempo, frame of the beat)
    observation_kind: np.ndarray  # (slot, tempo, frame of the beat): 0 no beat, 1 beat, 2 downbeat


def _sigmoid(logits: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.asarray(logits, dtype=np.float64)))


def _tempo_transitions(intervals: np.ndarray) -> np.ndarray:
    """Log probability of going from a beat of one length to one of another: exp(-lambda |to / from - 1|), the moves
    below the float resolution removed, normalized per origin."""
    ratio = intervals[None, :] / intervals[:, None]
    weights = np.exp(-TEMPO_CHANGE_LAMBDA * np.abs(ratio - 1.0))
    weights[weights <= np.spacing(1)] = 0.0
    weights /= weights.sum(axis=1, keepdims=True)
    with np.errstate(divide="ignore"):
        return np.log(weights)


def _build_model() -> _BarModel:
    shortest = int(np.floor(60.0 * FRAMES_PER_SECOND / MAX_BEATS_PER_MINUTE))
    longest = int(np.ceil(60.0 * FRAMES_PER_SECOND / MIN_BEATS_PER_MINUTE))
    intervals = np.arange(shortest, longest + 1)
    slots = [(meter, beat) for meter in METERS for beat in range(meter)]
    slot_index = {slot: index for index, slot in enumerate(slots)}
    width = len(METERS)
    predecessors = np.zeros((len(slots), width), dtype=np.int64)
    costs = np.full((len(slots), width), -np.inf)
    for index, (meter, beat) in enumerate(slots):
        if beat > 0:
            predecessors[index, 0] = slot_index[(meter, beat - 1)]
            costs[index, 0] = 0.0
            continue
        for column, previous in enumerate(METERS):
            predecessors[index, column] = slot_index[(previous, previous - 1)]
            if len(METERS) == 1:
                costs[index, column] = 0.0
            elif previous == meter:
                costs[index, column] = np.log1p(-METER_CHANGE_PROBABILITY)
            else:
                costs[index, column] = np.log(METER_CHANGE_PROBABILITY / (len(METERS) - 1))
    positions = np.arange(intervals.max())
    is_valid = positions[None, :] < intervals[:, None]
    slot_beats = np.array([beat for _, beat in slots])
    slot_meters = np.array([meter for meter, _ in slots])
    kind = np.where(positions[None, None, :] == 0, np.where(slot_beats == 0, 2, 1)[:, None, None], 0)
    kind = np.broadcast_to(kind, (len(slots), len(intervals), len(positions))).copy()
    return _BarModel(intervals, slot_meters, slot_beats, predecessors, costs,
                     _tempo_transitions(intervals), is_valid, kind)


def _peak_values(activation: np.ndarray) -> np.ndarray:
    """Each frame takes the highest activation within `PEAK_REACH` frames: a peak then weighs the same whether it is 1
    or 3 frames wide, and a beat may sit a frame off the peak at no cost."""
    padded = np.pad(activation, PEAK_REACH, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * PEAK_REACH + 1)
    return windows.max(axis=1)


def _observation_log_densities(beat: np.ndarray, downbeat: np.ndarray) -> np.ndarray:
    """(frame, kind) log densities of the 3 kinds of state: no beat, a beat that is not a downbeat, a downbeat."""
    beat, downbeat = _peak_values(beat), _peak_values(downbeat)
    beat_only = np.maximum(beat - downbeat, ACTIVATION_FLOOR / 2)
    no_beat = np.maximum(1.0 - beat_only - downbeat, ACTIVATION_FLOOR / 2) / (OBSERVATION_LAMBDA - 1)
    return np.log(np.stack([no_beat, beat_only, downbeat], axis=1))


def _viterbi(model: _BarModel, densities: np.ndarray) -> list[tuple[int, int, int]]:
    """Most likely (slot, tempo, frame of the beat) of each frame."""
    slot_count, tempo_count = len(model.slot_meters), len(model.intervals)
    tempos = np.arange(tempo_count)
    last = model.intervals - 1
    invalid = np.repeat(~model.is_valid[None, :, :], slot_count, axis=0)
    score = np.where(invalid, -np.inf, 0.0) + densities[0][model.observation_kind]
    backpointers = np.empty((len(densities), slot_count, tempo_count), dtype=np.int16)
    for frame in range(1, len(densities)):
        ends = score[:, tempos, last]  # (slot, tempo): the last frame of each beat
        moves = (ends[model.predecessors] + model.predecessor_costs[:, :, None])[:, :, :, None] \
            + model.tempo_transitions[None, None, :, :]  # (slot, predecessor, from tempo, to tempo)
        moves = moves.reshape(slot_count, -1, tempo_count)
        best = moves.argmax(axis=1)
        backpointers[frame] = best
        advanced = np.full_like(score, -np.inf)
        advanced[:, :, 1:] = score[:, :, :-1]
        advanced[:, :, 0] = np.take_along_axis(moves, best[:, None, :], axis=1)[:, 0, :]
        advanced[invalid] = -np.inf
        score = advanced + densities[frame][model.observation_kind]
        score -= score.max()
    slot, tempo, position = np.unravel_index(int(np.argmax(score)), score.shape)
    path = [(int(slot), int(tempo), int(position))]
    for frame in range(len(densities) - 1, 0, -1):
        if position > 0:
            position -= 1
        else:
            pointer = int(backpointers[frame, slot, tempo])
            slot = int(model.predecessors[slot, pointer // tempo_count])
            tempo = pointer % tempo_count
            position = int(model.intervals[tempo]) - 1
        path.append((int(slot), int(tempo), int(position)))
    path.reverse()
    return path


def decode_beats(beat_logits: np.ndarray, downbeat_logits: np.ndarray) -> DecodedBeats:
    """Beats and downbeats in seconds from the logits of Beat This (`FRAMES_PER_SECOND`). Empty if no frame has a
    beat activation above `ACTIVITY_THRESHOLD`."""
    beat = _sigmoid(beat_logits)
    downbeat = np.minimum(_sigmoid(downbeat_logits), beat)
    active = np.flatnonzero(beat > ACTIVITY_THRESHOLD)
    if len(active) == 0:
        return DecodedBeats([], [])
    first, last = max(0, int(active[0]) - PEAK_REACH), min(len(beat), int(active[-1]) + PEAK_REACH + 1)
    model = _build_model()
    path = _viterbi(model, _observation_log_densities(beat[first:last], downbeat[first:last]))
    beats: list[float] = []
    downbeats: list[float] = []
    for offset, (slot, _tempo, position) in enumerate(path):
        if position != 0:
            continue
        frame = first + offset
        low = max(0, frame - PEAK_REACH)
        window = beat[low:frame + PEAK_REACH + 1]
        peak = low + int(np.argmax(window)) if window.max() > beat[frame] else frame
        seconds = peak / FRAMES_PER_SECOND
        beats.append(seconds)
        if model.slot_beats[slot] == 0:
            downbeats.append(seconds)
    return DecodedBeats(beats, downbeats)
