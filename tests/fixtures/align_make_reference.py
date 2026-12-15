"""Generates the reference score of the score_work fixture: the same notes as quarter notes, as if it were the OMR.

It undoes the fixture's rubato (inverts its beat-to-seconds map) and rounds to twelfths of a quarter note,
so eighths, sixteenths and the triplet fit. To look like a real OMR, 1 of every 9 notes is omitted.
Usage (single environment with the omr extra): .venv/bin/python tests/fixtures/align_make_reference.py
"""
import json
import sys
from fractions import Fraction
from pathlib import Path

from music21 import chord, clef, meter, note, stream

sys.path.insert(0, str(Path(__file__).parent))
from score_make_fixture import BARS, warp

DROP_EVERY = 9
GRID = 12


def unwarp(seconds: float) -> float:
    """Inverse of the warp by bisection: seconds to quarter notes."""
    low, high = -1.0, BARS * 4 + 1.0
    for _ in range(60):
        middle = (low + high) / 2
        if warp(middle) < seconds:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def main() -> None:
    fixture = Path(__file__).parent / "score_work" / "Transcription" / "midi" / "piano-stem.notes.json"
    notes = json.loads(fixture.read_text(encoding="utf-8"))["notes"]
    parts = {"R": stream.Part(), "L": stream.Part()}
    measures = {hand: [stream.Measure(number=bar + 1) for bar in range(BARS)] for hand in parts}
    for hand, part_measures in measures.items():
        part_measures[0].insert(0, clef.TrebleClef() if hand == "R" else clef.BassClef())
        part_measures[0].insert(0, meter.TimeSignature("4/4"))
    by_onset: dict[tuple[str, Fraction], list[int]] = {}
    for index, item in enumerate(notes):
        if index % DROP_EVERY == DROP_EVERY - 1:
            continue
        position = Fraction(round(unwarp(item["start"]) * GRID), GRID)
        hand = "R" if item["pitch"] >= 64 else "L"
        by_onset.setdefault((hand, position), []).append(item["pitch"])
    for (hand, position), pitches in by_onset.items():
        bar = int(position // 4)
        element = note.Note(pitches[0]) if len(pitches) == 1 else chord.Chord(sorted(set(pitches)))
        element.quarterLength = Fraction(1, 3) if position.denominator % 3 == 0 else Fraction(1, 2)
        measures[hand][bar].insert(position - bar * 4, element)
    score = stream.Score()
    for hand, part in parts.items():
        for measure in measures[hand]:
            measure.makeRests(fillGaps=True, inPlace=True, timeRangeFromBarDuration=True)
            part.append(measure)
        score.insert(0, part)
    target = Path(__file__).parent / "align_reference.musicxml"
    score.write("musicxml", fp=str(target))
    print(f"Written {target}")


if __name__ == "__main__":
    main()
