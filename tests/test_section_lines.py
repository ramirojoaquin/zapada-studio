"""Reparto de una sección en líneas (zapada.transcription.section_lines)."""
from zapada.transcription.section_lines import count_lines, count_voices, measure_voices, split_lines


def note(pitch: int, start: float, end: float, velocity: int = 80) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": velocity}


def chords(pitches: list[int], count: int = 20, length: float = 1.0) -> list[dict]:
    return [note(pitch, step * length, (step + 1) * length - 0.05) for step in range(count) for pitch in pitches]


def test_count_voices_ignores_neighbours_and_overtones():
    assert count_voices([(60, 100), (61, 50)]) == 1
    assert count_voices([(60, 100), (72, 40)]) == 1
    assert count_voices([(60, 100), (64, 90), (67, 80)]) == 3


def test_a_melody_is_one_line():
    melody = [note(60 + step % 5, step * 0.5, step * 0.5 + 0.45) for step in range(40)]
    assert count_lines(melody) == 1
    assert split_lines(melody, 1) == [1] * len(melody)


def test_three_part_chords_make_three_lines_highest_first():
    notes = chords([76, 67, 60])
    assert count_lines(notes) == 3
    lines = split_lines(notes, 3)
    by_pitch = {pitch: {line for item, line in zip(notes, lines, strict=True) if item["pitch"] == pitch}
                for pitch in (76, 67, 60)}
    assert by_pitch == {76: {1}, 67: {2}, 60: {3}}


def test_measure_voices_shares_add_up():
    shares = measure_voices([*chords([76, 67]), note(70, 25, 30)])
    assert abs(sum(shares.values()) - 1) < 0.01
    assert shares["2"] > shares["1"]


def test_converging_parts_keep_their_lines():
    upper = [note(72 - step, step, step + 0.9) for step in range(6)]
    lower = [note(60 + step, step, step + 0.9) for step in range(6)]
    lines = split_lines(upper + lower, 2)
    assert set(lines[:6]) == {1} and set(lines[6:]) == {2}
