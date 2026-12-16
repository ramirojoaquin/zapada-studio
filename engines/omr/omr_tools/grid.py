"""Beat grid and rhythmic quantization. Pure logic, no external dependencies."""
from __future__ import annotations

import itertools
import math
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from statistics import median

from zapada.errors import CodedError

MIN_DURATION = Fraction(1, 4)  # a sixteenth note, in quarter notes
DUPLE_DIVISIONS = 4
TRIPLET_DIVISIONS = 3
TRIPLET_ADVANTAGE = 0.6  # the triplet wins if its error is below this fraction of the binary one


@dataclass(frozen=True)
class QuantizedNote:
    pitch: int
    start: Fraction  # in quarter notes from the first beat
    end: Fraction
    velocity: int | None
    hand: str | None
    lyric: str | None = None


def extend_beats(beats: list[float], count_before: int = 0, count_after: int = 0) -> list[float]:
    """Adds extrapolated beats with the interval of each edge (for notes outside the tracking)."""
    if len(beats) < 2:
        raise CodedError("beats-too-few")
    head_step = beats[1] - beats[0]
    tail_step = beats[-1] - beats[-2]
    head = [beats[0] - head_step * (i + 1) for i in range(count_before)][::-1]
    tail = [beats[-1] + tail_step * (i + 1) for i in range(count_after)]
    return head + list(beats) + tail


def beat_position(time: float, beats: list[float]) -> float:
    """Fractional position in beats (0 = first beat), interpolating linearly and extrapolating at the edges."""
    if len(beats) < 2:
        raise CodedError("beats-too-few")
    if time <= beats[0]:
        return (time - beats[0]) / (beats[1] - beats[0])
    if time >= beats[-1]:
        return len(beats) - 1 + (time - beats[-1]) / (beats[-1] - beats[-2])
    index = bisect_right(beats, time) - 1
    return index + (time - beats[index]) / (beats[index + 1] - beats[index])


def _grid_error(fractions: list[float], divisions: int) -> float:
    return sum(abs(fraction - round(fraction * divisions) / divisions) for fraction in fractions)


def choose_beat_divisions(fractions: list[float], duple: int = DUPLE_DIVISIONS) -> int:
    """Picks `duple` (4, sixteenths, or 2, eighths) or 3 (triplet) for a beat according to where its onsets fall."""
    if len(fractions) < 2:
        return duple
    duple_error = _grid_error(fractions, duple)
    triplet_error = _grid_error(fractions, TRIPLET_DIVISIONS)
    return TRIPLET_DIVISIONS if triplet_error < duple_error * TRIPLET_ADVANTAGE else duple


def quantize_position(position: float, divisions: int) -> Fraction:
    beat = int(position // 1)
    step = round((position - beat) * divisions)
    return Fraction(beat) + Fraction(step, divisions)


def quantize_notes(notes: list[dict], beats: list[float], duple: int = DUPLE_DIVISIONS) -> list[QuantizedNote]:
    """Snaps each note to the grid: binary (`duple` steps per beat) or ternary is decided per beat from the onsets."""
    onset_positions = [beat_position(note["start"], beats) for note in notes]
    fractions_by_beat: dict[int, list[float]] = {}
    for position in onset_positions:
        beat = int(position // 1)
        fractions_by_beat.setdefault(beat, []).append(position - beat)
    divisions_by_beat = {beat: choose_beat_divisions(values, duple) for beat, values in fractions_by_beat.items()}

    quantized = []
    for note, onset_position in zip(notes, onset_positions, strict=True):
        divisions = divisions_by_beat[int(onset_position // 1)]
        start = quantize_position(onset_position, divisions)
        end_position = beat_position(note["end"], beats)
        end = quantize_position(end_position, divisions_by_beat.get(int(end_position // 1), duple))
        shortest = Fraction(1, duple) if divisions == duple else MIN_DURATION
        if end - start < shortest:
            end = start + shortest
        quantized.append(QuantizedNote(note["pitch"], start, end, note.get("velocity"), note.get("hand"),
                                   note.get("lyric")))
    return sorted(quantized, key=lambda quantized_note: (quantized_note.start, quantized_note.pitch))


def measure_starts(beats: list[float], downbeats: list[float]) -> list[int]:
    """Beat index where each measure starts, from the downbeat times."""
    starts = []
    for downbeat in downbeats:
        index = min(range(len(beats)), key=lambda candidate: abs(beats[candidate] - downbeat))
        if not starts or index > starts[-1]:
            starts.append(index)
    if not starts:
        raise CodedError("downbeats-missing")
    return starts


def measure_lengths(starts: list[int], total_beats: int) -> list[tuple[int, int]]:
    """Pairs (start, length in beats). A pickup comes first if the first downbeat is not beat 0."""
    boundaries = ([0] if starts[0] > 0 else []) + starts + [max(total_beats, starts[-1] + 1)]
    lengths = [(boundaries[i], boundaries[i + 1] - boundaries[i]) for i in range(len(boundaries) - 1)]
    typical = median(length for _, length in lengths[1:] or lengths)
    # The last measure is trimmed to what exists: never longer than the typical one
    last_start, last_length = lengths[-1]
    lengths[-1] = (last_start, min(last_length, int(typical)) or 1)
    return lengths


def estimate_fixed_beats(notes: list[dict]) -> tuple[list[float], list[float]]:
    """Fallback without audio: a fixed beat whose tempo (40 to 180 bpm) best aligns the onsets; measures of 4 beats."""
    if not notes:
        raise CodedError("no-notes-for-tempo")
    onsets = sorted(note["start"] for note in notes)
    first, last = onsets[0], max(note["end"] for note in notes)
    best_period, best_score = 0.5, -1.0
    for bpm in range(40, 181):
        period = 60.0 / bpm
        score = sum(
            1 - 2 * abs(((onset - first) / period) % 1 - round(((onset - first) / period) % 1)) for onset in onsets
        )
        if score > best_score:
            best_period, best_score = period, score
    count = int((last - first) / best_period) + 2
    beats = [first + i * best_period for i in range(count)]
    return beats, beats[::4]


def fit_beats_to_notes(notes: list[dict], beats: list[float]) -> list[float]:
    """Extends the grid to cover the notes that fall more than half a sixteenth outside the beats."""
    tolerance = 1 / (2 * DUPLE_DIVISIONS)
    first = min(beat_position(note["start"], beats) for note in notes)
    last = max(beat_position(note["end"], beats) for note in notes)
    before = math.ceil(-first - tolerance) if first < -tolerance else 0
    after = math.ceil(last - (len(beats) - 1) - tolerance) if last > len(beats) - 1 + tolerance else 0
    return extend_beats(beats, before, after) if before or after else list(beats)


NOTATABLE_DENOMINATORS = (1, 2, 3, 4, 6, 8)


def _grid_of(value: Fraction) -> int | None:
    """3 if it falls on thirds, 4 if on quarters, None if it is a whole beat (fits both)."""
    if value.denominator == 1:
        return None
    return TRIPLET_DIVISIONS if value.denominator % 3 == 0 else DUPLE_DIVISIONS


def is_writable(start: Fraction, end: Fraction) -> bool:
    """A span is writable if, cut at the beats it crosses, each piece stays on a single grid."""
    if end <= start:
        return False
    cuts = [start] + [Fraction(beat) for beat in range(math.floor(start) + 1, math.ceil(end))] + [end]
    for piece_start, piece_end in itertools.pairwise(cuts):
        grids = {_grid_of(piece_start), _grid_of(piece_end)} - {None}
        if len(grids) > 1 or (piece_end - piece_start).denominator not in NOTATABLE_DENOMINATORS:
            return False
    return True


def notatable_length(start: Fraction, end: Fraction, next_start: Fraction | None = None) -> Fraction:
    """Writable duration: the end falls on the same grid (quarters or thirds) as the start, or on a whole beat, and
    never after `next_start`."""
    candidates = [Fraction(round(end * 4), 4)]
    if is_writable(start, end):
        candidates.append(end)
    if start.denominator % 3 == 0 or start.denominator == 1:
        candidates.append(Fraction(round(end * 3), 3))
    snapped_end = min(candidates, key=lambda candidate: abs(candidate - end))
    if start.denominator % 3 == 0 and snapped_end.denominator not in (1, 3):
        snapped_end = Fraction(round(end * 3), 3)
    if next_start is not None and snapped_end < next_start and int(snapped_end) == int(next_start):
        next_is_triplet = next_start.denominator % 3 == 0
        if (snapped_end.denominator % 3 == 0) != next_is_triplet:
            divisions = TRIPLET_DIVISIONS if next_is_triplet else DUPLE_DIVISIONS
            candidate = Fraction(round(end * divisions), divisions)
            if candidate > start:
                snapped_end = candidate
    length = snapped_end - start
    if not is_writable(start, start + length) or length < MIN_DURATION / 2:
        length = max(Fraction(round(float(end - start) * 4), 4), MIN_DURATION)
    if next_start is not None and start + length > next_start:
        length = next_start - start  # never over the next onset (the writer splits it into writable pieces)
    return length
