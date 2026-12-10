"""Reference score (MusicXML from the OMR): onset events in quarter notes and measures with their meter.

The OMR can lose measures (jumps in the numbering) and get the meter wrong. Missing measures are restored as empty
measures of the length of the previous one, so the timeline of the score leaves room for the material the
performance does play.
"""
from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from omr_tools.align import AlignmentRejected, OnsetEvent, group_onsets

METER_TOLERANCE = 0.25  # quarter notes: the real content of the measure matches the written meter
METER_WINDOW = 3  # measures on each side for the most common meter when the written one does not fit
SCORE_ONSET_GROUP = 1e-6  # in the score the chords fall at the exact same position


@dataclass(frozen=True)
class ReferenceMeasure:
    number: int
    offset: float  # quarter notes from the start, counting the restored measures
    length: float  # quarter notes it takes in the score
    numerator: int  # quarter notes of the measure for the draft
    is_placeholder: bool  # measure the OMR lost


@dataclass(frozen=True)
class ScoreReference:
    events: list[OnsetEvent]  # positions in quarter notes on the timeline with restored measures
    measures: list[ReferenceMeasure]

    def measure_boundaries(self) -> list[float]:
        """Start of each measure in quarter notes, plus the end of the last one."""
        return [measure.offset for measure in self.measures] + [self.measures[-1].offset + self.measures[-1].length]


def infer_numerators(declared: list[float | None], lengths: list[float]) -> list[int]:
    """Quarter notes per measure: the written meter if it fits the content; otherwise, the most common one around.

    A first measure shorter than its meter is a pickup and keeps its length.
    """
    rounded = [max(1, round(length)) for length in lengths]
    numerators = []
    for index, (written, length) in enumerate(zip(declared, lengths, strict=True)):
        if written is not None and abs(length - written) <= METER_TOLERANCE:
            numerators.append(max(1, round(written)))
        elif index == 0 and written is not None and length < written:
            numerators.append(rounded[0])
        else:
            window = rounded[max(0, index - METER_WINDOW):index + METER_WINDOW + 1]
            counts = Counter(window)
            best = max(counts.values())
            candidates = [value for value, count in counts.items() if count == best]
            numerators.append(min(candidates, key=lambda value: (abs(value - length), value)))
    return numerators


def fill_missing_measures(numbers: list[int], offsets: list[float], lengths: list[float],
                          numerators: list[int]) -> tuple[list[ReferenceMeasure], list[float]]:
    """Restores the measures that are missing according to the numbering. Returns the measures and, for each original
    measure, how many quarter notes its position shifts on the new timeline."""
    measures: list[ReferenceMeasure] = []
    shifts: list[float] = []
    shift = 0.0
    for index, (number, offset, length,
                numerator) in enumerate(zip(numbers, offsets, lengths, numerators, strict=True)):
        if index > 0 and number > numbers[index - 1] + 1:
            previous = measures[-1]
            for missing in range(numbers[index - 1] + 1, number):
                measures.append(ReferenceMeasure(missing, offset + shift, float(previous.numerator),
                                                 previous.numerator, True))
                shift += previous.numerator
        shifts.append(shift)
        measures.append(ReferenceMeasure(number, offset + shift, length, numerator, False))
    return measures, shifts


def load_reference(musicxml_path: Path) -> ScoreReference:
    """Reads the MusicXML with music21: onsets (without grace notes or tie continuations) and measures."""
    from music21 import converter, meter

    score = converter.parse(str(musicxml_path))
    if not score.parts:
        raise AlignmentRejected(f"{musicxml_path} has no staves")
    first_part_measures = list(score.parts[0].getElementsByClass("Measure"))
    if len(first_part_measures) < 2:
        raise AlignmentRejected(f"{musicxml_path} has fewer than 2 measures")
    numbers = [measure.number for measure in first_part_measures]
    if any(later <= earlier for earlier, later in itertools.pairwise(numbers)):
        raise AlignmentRejected(f"The measure numbering of {musicxml_path} is not increasing: it cannot be aligned")
    offsets = [float(measure.offset) for measure in first_part_measures]
    lengths = [later - earlier for earlier, later in itertools.pairwise(offsets)]
    lengths.append(max(float(part.getElementsByClass("Measure")[-1].duration.quarterLength) for part in score.parts))
    declared = []
    for measure in first_part_measures:
        signature = measure.timeSignature or measure.getContextByClass(meter.TimeSignature)
        declared.append(float(signature.barDuration.quarterLength) if signature else None)
    measures, shifts = fill_missing_measures(numbers, offsets, lengths, infer_numerators(declared, lengths))
    shift_by_number = dict(zip(numbers, shifts, strict=True))

    onsets: list[tuple[float, int]] = []
    for part in score.parts:
        for measure in part.getElementsByClass("Measure"):
            base = float(measure.offset) + shift_by_number.get(measure.number, 0.0)
            for element in measure.recurse().notes:
                if element.duration.quarterLength == 0:
                    continue
                position = base + float(element.getOffsetInHierarchy(measure))
                for single in element.notes if element.isChord else [element]:
                    if single.tie is not None and single.tie.type in ("stop", "continue"):
                        continue
                    onsets.append((position, single.pitch.midi))
    if not onsets:
        raise AlignmentRejected(f"{musicxml_path} has no notes")
    return ScoreReference(group_onsets(onsets, SCORE_ONSET_GROUP), measures)
