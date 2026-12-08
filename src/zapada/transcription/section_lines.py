"""Reparto de las notas de una sección (coro, trompetas, cuerdas...) en líneas: Coro 1, Coro 2... Lógica pura.

Una sección es una pista con varias voces del mismo timbre. Sus notas se reparten en líneas por registro y
continuidad, como zapada.transcription.hands reparte las del piano entre las manos, pero con N líneas y la 1 la más aguda:

- `count_lines`: cuántas líneas tiene la sección. Es la menor cantidad k tal que el tiempo con más de k notas a la
  vez no llega a LINE_OVERFLOW_SHARE del tiempo con notas, entre 1 y MAX_LINES.
- `split_lines`: recorre los ataques en orden (los que caen a menos de hands.ONSET_TOLERANCE forman un acorde) y elige
  para cada acorde la asignación de menor costo: el salto desde la última nota de cada línea, la distancia a su
  registro (los cuantiles de altura de toda la sección), ocupar una línea que todavía suena, cruzar una línea vecina
  que suena y meter 2 notas en la misma línea (divisi). Dentro de un acorde las líneas nunca se cruzan: la nota más
  aguda va a la línea de número menor.

Medido en docs/app.md ("Secciones: líneas"), con los coros y las trompetas de "una obra con coros".
"""
from __future__ import annotations

from itertools import combinations_with_replacement

from zapada.transcription.basic_pitch_notes import OVERTONE_SEMITONES
from zapada.transcription.hands import group_by_onset

MAX_LINES = 4
# El tiempo con más voces que las líneas elegidas que se tolera (se escribe en divisi dentro de una línea).
LINE_OVERFLOW_SHARE = 0.05
# Una sección de verdad tiene 2 voces o más durante al menos esta parte del tiempo con notas.
SECTION_SHARE = 0.25
GRID_SECONDS = 0.05
# Pesos del costo de cada asignación, en semitonos equivalentes.
LEAP_WEIGHT = 1.0
REGISTER_WEIGHT = 0.35
BUSY_COST = 10.0
CROSSING_WEIGHT = 2.0
DIVISI_COST = 9.0
# Una línea que calla más que esto vuelve a su registro: su última nota pesa menos.
REST_SECONDS = 2.0
OVERLAP_TOLERANCE = 0.04


def count_voices(sounding: list[tuple[int, int]]) -> int:
    """Las voces entre las notas (altura, intensidad) que suenan juntas: de la más fuerte a la más suave, sin contar
    las que caen a 1 semitono de otra ya contada ni un armónico (zapada.transcription.basic_pitch_notes) arriba de una más fuerte,
    la misma regla que zapada.transcription.section_polyphony.frame_voices aplica a la salida del modelo."""
    kept: list[int] = []
    for pitch, _ in sorted(sounding, key=lambda pair: -pair[1]):
        if any(abs(pitch - other) <= 1 or pitch - other in OVERTONE_SEMITONES for other in kept):
            continue
        kept.append(pitch)
    return len(kept)


def count_simultaneous(notes: list[dict]) -> list[int]:
    """Cuántas voces suenan a la vez en cada paso de GRID_SECONDS (`count_voices`)."""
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
    """La parte del tiempo con notas que tiene 1, 2, 3, 4 y 5 o más notas a la vez."""
    active = [count for count in count_simultaneous(notes) if count > 0]
    if not active:
        return {}
    return {str(voices): round(sum(1 for count in active if min(count, 5) == voices) / len(active), 3)
            for voices in range(1, 6)}


def count_lines(notes: list[dict]) -> int:
    """Las líneas de la sección: 1 si casi nunca hay 2 notas a la vez (no es una sección)."""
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
    """El registro de cada línea: los cuantiles de altura de la sección, de la más aguda a la más grave."""
    pitches = sorted(note["pitch"] for note in notes)
    centers = []
    for line in range(line_count):
        position = (1 - (line + 0.5) / line_count) * (len(pitches) - 1)
        centers.append(float(pitches[round(position)]))
    return centers


def split_lines(notes: list[dict], line_count: int) -> list[int]:
    """El número de línea (1 la más aguda) de cada nota, en el orden dado."""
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
