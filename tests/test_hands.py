"""Pruebas del reparto de manos (lógica pura)."""
from zapada.transcription.hands import group_by_onset, split_hands


def make_note(start, pitch, hand=None):
    return {"pitch": pitch, "start": start, "end": start + 0.4, "velocity": 70, "hand": hand}


def test_group_by_onset_joins_simultaneous_attacks():
    notes = [make_note(0.0, 40), make_note(0.02, 60), make_note(0.5, 62)]
    assert group_by_onset(notes) == [[0, 1], [2]]


def test_existing_hands_are_respected():
    notes = [make_note(0.0, 72, "L"), make_note(0.5, 40, "R")]
    assert split_hands(notes) == ["L", "R"]


def test_bass_and_melody_are_split_by_register():
    notes = []
    for beat in range(8):
        notes.append(make_note(beat * 0.5, 43 if beat % 2 == 0 else 50))
        notes.append(make_note(beat * 0.5 + 0.01, 72 + beat % 3))
    hands = split_hands(sorted(notes, key=lambda note: (note["start"], note["pitch"])))
    for note, hand in zip(sorted(notes, key=lambda note: (note["start"], note["pitch"])), hands, strict=True):
        assert hand == ("L" if note["pitch"] < 60 else "R")


def test_single_voice_follows_the_register_with_continuity():
    low_phrase = [make_note(i * 0.4, 40 + i % 3) for i in range(6)]
    high_phrase = [make_note(3 + i * 0.4, 76 + i % 3) for i in range(6)]
    hands = split_hands(low_phrase + high_phrase)
    assert hands[:6] == ["L"] * 6
    assert hands[6:] == ["R"] * 6


def test_a_wide_chord_does_not_stretch_one_hand():
    chord = [make_note(0.0, pitch) for pitch in (36, 43, 48, 64, 67, 72)]
    hands = split_hands(chord)
    left = [note["pitch"] for note, hand in zip(chord, hands, strict=True) if hand == "L"]
    right = [note["pitch"] for note, hand in zip(chord, hands, strict=True) if hand == "R"]
    assert max(left) - min(left) <= 14 and max(right) - min(right) <= 14
    assert max(left) < min(right)


def test_partial_hand_info_is_kept_for_the_marked_notes():
    notes = [make_note(0.0, 50, "R"), make_note(0.5, 70)]
    hands = split_hands(notes)
    assert hands[0] == "R"


def test_crossed_known_hands_in_the_middle_of_the_piece_are_kept():
    notes = [
        {"start": 0.0, "pitch": 48}, {"start": 0.0, "pitch": 72},
        {"start": 1.0, "pitch": 50, "hand": "R"}, {"start": 1.0, "pitch": 74, "hand": "L"},
        {"start": 1.0, "pitch": 62},
        {"start": 2.0, "pitch": 47},
    ]
    hands = split_hands(notes)
    assert hands[2] == "R" and hands[3] == "L"
    assert hands[0] == "L" and hands[1] == "R" and hands[5] == "L"
