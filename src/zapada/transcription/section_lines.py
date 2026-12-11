"""Split of a section's notes (choir, trumpets, strings...) into lines: Choir 1, Choir 2... Pure logic.

A section is a track with several voices of the same timbre. Its notes are split into lines by register and
continuity, as zapada.transcription.hands splits the piano's between the hands, but with N lines and line 1 the
highest:

- `count_lines`: how many lines the section has. It is the smallest number k such that the time with more than k notes
  at once does not reach LINE_OVERFLOW_SHARE of the time with notes, between 1 and MAX_LINES.
- `split_lines`: walks the attacks in order (those within hands.ONSET_TOLERANCE form a chord) and for each chord chooses
  the lowest-cost assignment: the jump from each line's last note, the distance to its register (the pitch quantiles
  of the whole section), occupying a line that is still sounding, crossing a neighboring line that sounds and putting 2
  notes in the same line (divisi). Within a chord the lines never cross: the highest note goes to the lowest-numbered
  line.

Measured in docs/app.md ("Secciones: líneas"), with the choirs and trumpets of a work with choirs.
"""
from __future__ import annotations

from itertools import combinations_with_replacement

from zapada.transcription.basic_pitch_notes import OVERTONE_SEMITONES
from zapada.transcription.hands import group_by_onset

MAX_LINES = 4
# The time with more voices than the chosen lines that is tolerated (written as divisi within a line).
LINE_OVERFLOW_SHARE = 0.05
# A real section has 2 voices or more for at least this share of the time with notes.
SECTION_SHARE = 0.25
GRID_SECONDS = 0.05
# Weights of each assignment's cost, in equivalent semitones.
LEAP_WEIGHT = 1.0
REGISTER_WEIGHT = 0.35
BUSY_COST = 10.0
CROSSING_WEIGHT = 2.0
DIVISI_COST = 9.0
# A line that is silent longer than this goes back to its register: its last note weighs less.
REST_SECONDS = 2.0
OVERLAP_TOLERANCE = 0.04


def count_voices(sounding: list[tuple[int, int]]) -> int:
    """The voices among the notes (pitch, intensity) sounding together: from the strongest to the softest, not
    counting those within 1 semitone of one already counted nor a harmonic (zapada.transcription.basic_pitch_notes)
    above a stronger one, the same rule zapada.transcription.section_polyphony.frame_voices applies to the model's
    output."""
    kept: list[int] = []
    for pitch, _ in sorted(sounding, key=lambda pair: -pair[1]):
        if any(abs(pitch - other) <= 1 or pitch - other in OVERTONE_SEMITONES for other in kept):
            continue
        kept.append(pitch)
    return len(kept)


def count_simultaneous(notes: list[dict]) -> list[int]:
    """How many voices sound at once in each GRID_SECONDS step (`count_voices`)."""
    if not notes:
        return []
    steps = int(max(note["end"] for note in notes) / GRID_SECONDS) + 2
    grid: list[list[tuple[int, int]]] = [[] for _ in range(steps)]
    for note in notes:
        first = int(note["start"] / GRID_SECONDS)
        last = max(first + 1, int(note["end"] / GRID_SECONDS))
        for step in range(first, last):
            grid[step].append((note["pitch"], note.get("velocity", 64)))
    return [count_voices(sounding) for sounding in grid]


def measure_voices(notes: list[dict]) -> dict[str, float]:
    """The share of time with notes that has 1, 2, 3, 4 and 5 or more notes at once."""
    active = [count for count in count_simultaneous(notes) if count > 0]
    if not active:
        return {}
    return {str(voices): round(sum(1 for count in active if min(count, 5) == voices) / len(active), 3)
            for voices in range(1, 6)}


def count_lines(notes: list[dict]) -> int:
    """The section's lines: 1 if there are almost never 2 notes at once (it is not a section)."""
    active = [count for count in count_simultaneous(notes) if count > 0]
    if not active:
        return 1
    if sum(1 for count in active if count >= 2) / len(active) < SECTION_SHARE:
        return 1
    for lines in range(2, MAX_LINES + 1):
        if sum(1 for count in active if count > lines) / len(active) < LINE_OVERFLOW_SHARE:
            return lines
    return MAX_LINES


def line_centers(notes: list[dict], line_count: int) -> list[float]:
    """The register of each line: the section's pitch quantiles, from the highest to the lowest."""
    pitches = sorted(note["pitch"] for note in notes)
    centers = []
    for line in range(line_count):
        position = (1 - (line + 0.5) / line_count) * (len(pitches) - 1)
        centers.append(float(pitches[round(position)]))
    return centers


def split_lines(notes: list[dict], line_count: int) -> list[int]:
    """The line number (1 the highest) of each note, in the given order."""
    if not notes:
        return []
    if line_count <= 1:
        return [1] * len(notes)
    order = sorted(range(len(notes)), key=lambda index: (notes[index]["start"], -notes[index]["pitch"]))
    ordered = [notes[index] for index in order]
    centers = line_centers(notes, line_count)
    last_pitch: list[float | None] = [None] * line_count
    last_end = [float("-inf")] * line_count
    assigned = [0] * len(notes)

    def cost(pitch: int, start: float, line: int) -> float:
        value = REGISTER_WEIGHT * abs(pitch - centers[line])
        previous = last_pitch[line]
        if previous is not None:
            rest = start - last_end[line]
            leap = abs(pitch - previous)
            value += LEAP_WEIGHT * leap * (0.3 if rest > REST_SECONDS else 1.0)
        if last_end[line] > start + OVERLAP_TOLERANCE:
            value += BUSY_COST
        for other in range(line_count):
            if other == line or last_end[other] <= start + OVERLAP_TOLERANCE or last_pitch[other] is None:
                continue
            if other < line and last_pitch[other] < pitch:
                value += CROSSING_WEIGHT * (pitch - last_pitch[other])
            if other > line and last_pitch[other] > pitch:
                value += CROSSING_WEIGHT * (last_pitch[other] - pitch)
        return value

    for group in group_by_onset(ordered):
        members = sorted(group, key=lambda index: -ordered[index]["pitch"])
        best: tuple[float, tuple[int, ...]] | None = None
        for lines in combinations_with_replacement(range(line_count), len(members)):
            total = DIVISI_COST * (len(lines) - len(set(lines)))
            for member, line in zip(members, lines, strict=True):
                total += cost(ordered[member]["pitch"], ordered[member]["start"], line)
            if best is None or total < best[0]:
                best = (total, lines)
        for member, line in zip(members, best[1], strict=True):
            note = ordered[member]
            assigned[order[member]] = line + 1
            last_pitch[line] = note["pitch"]
            last_end[line] = max(last_end[line], note["end"])
    return assigned
