"""Tests of the harmony: spelling, keys and chord reading."""
import pytest

from zapada.score.harmony import (
    ALL_KEYS,
    Key,
    chord_symbol,
    estimate_key,
    find_key,
    parse_chord_symbol,
    read_chord,
    spell_pitch,
)

C4, E4, G4 = 60, 64, 67


def names(reading):
    return [note.name() for note in reading.spelled]


@pytest.mark.parametrize(
    "pitches, symbol",
    [
        ([48, 57, 64, 67], "C6"),
        ([57, 60, 64, 67], "Am7"),
        ([59, 62, 65, 69], "Bm7b5"),
        ([55, 59, 62, 66, 69, 73], "Gmaj9#11"),
        ([60, 63, 66, 69], "Cdim7"),
        ([60, 64, 68], "Caug"),
        ([60, 64, 67, 70, 73], "C7b9"),
        ([60, 64, 67, 70, 75], "C7#9"),
        ([60, 64, 67, 70, 74, 77, 81], "C13"),
        ([60, 64, 67, 74], "Cadd9"),
        ([60, 64, 67, 69, 74], "C6/9"),
        ([60, 64, 67], "C"),
        ([60, 63, 67], "Cm"),
        ([60, 64, 67, 71], "Cmaj7"),
        ([60, 64, 67, 70], "C7"),
    ],
)
def test_reads_required_symbols(pitches, symbol):
    assert read_chord(pitches).symbol == symbol


def test_first_inversion_is_slash_chord():
    reading = read_chord([E4, G4, 72])
    assert reading.symbol == "C/E"
    assert reading.inversion == 1
    assert reading.root.name() == "C5"
    assert reading.bass.name() == "E4"


def test_third_inversion_dominant():
    reading = read_chord([53, 55, 59, 62])
    assert reading.symbol == "G7/F"
    assert reading.inversion == 3
    assert reading.quality == "dominant"


def test_second_inversion_and_root_position():
    assert read_chord([55, 60, 64]).inversion == 2
    assert read_chord([60, 64, 67]).inversion == 0


def test_octave_doublings_do_not_change_reading():
    assert read_chord([48, 60, 64, 67, 72, 76]).symbol == "C"
    assert read_chord([36, 60, 64, 67]).intervals == ("R", "3", "5")


def test_qualities_and_intervals_of_extended_chord():
    reading = read_chord([55, 59, 62, 66, 69, 73])
    assert reading.quality == "major"
    assert reading.intervals == ("R", "3", "5", "7", "9", "#11")
    assert reading.root.name() == "G3"


@pytest.mark.parametrize(
    "pitches, quality",
    [
        ([60, 63, 66], "diminished"),
        ([59, 62, 65, 69], "half-diminished"),
        ([60, 64, 68], "augmented"),
        ([60, 65, 67], "suspended"),
        ([60, 64, 67, 70], "dominant"),
    ],
)
def test_quality(pitches, quality):
    assert read_chord(pitches).quality == quality


def test_sus_symbols():
    assert read_chord([60, 65, 67]).symbol == "Csus4"
    assert read_chord([60, 62, 67]).symbol == "Csus2"


def test_single_note():
    reading = read_chord([61])
    assert reading.quality == "note"
    assert reading.symbol == "Db"
    assert reading.intervals == ("R",)
    assert reading.inversion == 0
    assert read_chord([61, 73]).quality == "note"


def test_power_chord():
    reading = read_chord([48, 55, 60])
    assert reading.quality == "power"
    assert reading.symbol == "C5"
    assert reading.intervals == ("R", "5")


def test_two_note_thirds():
    major = read_chord([60, 64])
    assert (major.quality, major.symbol) == ("major", "C(no5)")
    minor = read_chord([60, 63])
    assert (minor.quality, minor.symbol) == ("minor", "Cm(no5)")
    assert read_chord([64, 72]).symbol == "C(no5)/E"


def test_interval_with_name():
    reading = read_chord([60, 66])
    assert reading.quality == "interval"
    assert reading.symbol == "C F#"
    assert reading.interval_name == "tritone"
    assert reading.root is None
    assert read_chord([60, 61]).interval_name == "minor second"
    assert read_chord([60, 62]).interval_name == "major second"
    assert read_chord([60, 70]).interval_name == "minor seventh"
    assert read_chord([60, 71]).interval_name == "major seventh"


def test_empty_is_none():
    assert read_chord([]) is None


def test_spelling_without_key_uses_default_names():
    assert [spell_pitch(pitch, None).name() for pitch in (60, 61, 63, 66, 68, 70)] == [
        "C4", "Db4", "Eb4", "F#4", "Ab4", "Bb4"]


def test_spelling_with_keys():
    d_major = find_key("D major")
    assert spell_pitch(61, d_major).name() == "C#4"
    assert spell_pitch(66, d_major).name() == "F#4"
    f_major = find_key("F major")
    assert spell_pitch(70, f_major).name() == "Bb4"
    assert spell_pitch(66, f_major).name() == "Gb4"
    f_sharp_major = find_key("F# major")
    assert spell_pitch(65, f_sharp_major).name() == "E#4"
    assert spell_pitch(60, find_key("B major")).name() == "C4"
    assert spell_pitch(68, find_key("A minor")).name() == "G#4"
    assert spell_pitch(61, find_key("D minor")).name() == "C#4"


def test_cb4_is_midi_59_and_b_sharp_3_is_60():
    assert spell_pitch(59, Key("G", -1, "major", -6)).name() == "Cb4"
    gb_major = Key("G", -1, "major", -6)
    assert spell_pitch(59, gb_major).octave == 4
    assert spell_pitch(60, Key("C", 1, "major", 7)).name() == "B#3"


def test_chord_spelled_in_flat_key():
    gb_major = Key("G", -1, "major", -6)
    reading = read_chord([66, 70, 73], gb_major)
    assert reading.symbol == "Gb"
    assert names(reading) == ["Gb4", "Bb4", "Db5"]


def test_chord_spelled_in_sharp_key():
    reading = read_chord([66, 70, 73], find_key("F# major"))
    assert names(reading) == ["F#4", "A#4", "C#5"]
    assert reading.symbol == "F#"


def test_double_accidental_triggers_respelling():
    reading = read_chord([63, 67, 70], find_key("B major"))
    assert reading.symbol == "Eb"
    assert all(abs(note.alter) <= 1 for note in reading.spelled)


def test_dim7_spells_with_double_flat():
    assert names(read_chord([60, 63, 66, 69])) == ["C4", "Eb4", "Gb4", "Bbb4"]


def test_key_alter_for_letter():
    assert find_key("C major").alter_for_letter("F") == 0
    f_major = find_key("F major")
    assert f_major.alter_for_letter("B") == -1
    assert f_major.alter_for_letter("E") == 0
    e_minor = find_key("E minor")
    assert e_minor.alter_for_letter("F") == 1
    assert e_minor.alter_for_letter("C") == 0
    assert find_key("Eb minor").alter_for_letter("D") == -1


def test_all_keys_round_trip():
    assert len(ALL_KEYS) == 24
    assert [key.mode for key in ALL_KEYS] == ["major"] * 12 + ["minor"] * 12
    assert all(abs(key.sharps) <= 6 for key in ALL_KEYS)
    for key in ALL_KEYS:
        assert find_key(key.label()) == key
    assert find_key("C# minor").label() == "C# minor"
    assert find_key("Eb major").tonic() == "Eb"
    assert find_key("H major") is None


def test_estimate_key_c_major_scale():
    pitches = [60, 62, 64, 65, 67, 69, 71, 72]
    weights = [2.0, 1.0, 1.0, 1.0, 1.5, 1.0, 0.5, 2.0]
    estimate = estimate_key(pitches, weights)
    assert estimate.key.label() == "C major"
    assert 0.5 < estimate.correlation <= 1.0


def test_estimate_key_a_harmonic_minor():
    pitches = [57, 59, 60, 62, 64, 65, 68, 69]
    weights = [2.0, 0.5, 1.0, 1.0, 1.5, 0.5, 1.0, 2.0]
    assert estimate_key(pitches, weights).key.label() == "A minor"


def test_estimate_key_without_notes_or_weight():
    assert estimate_key([], []) is None
    assert estimate_key([60, 64], [0.0, 0.0]) is None


@pytest.mark.parametrize(
    "pitches, symbol",
    [
        ([60, 64, 68, 71], "Cmaj7#5"),
        ([60, 64, 68, 70], "C7#5"),
    ],
)
def test_augmented_fifth_with_seventh_is_not_a_flat_thirteenth(pitches, symbol):
    reading = read_chord(pitches)
    assert reading.symbol == symbol
    assert reading.quality == "augmented"
    assert "#5" in reading.intervals
    assert "b13" not in reading.intervals


def roles_by_name(reading):
    return [(note.name(), role) for note, role in zip(reading.spelled, reading.roles, strict=True)]


def test_roles_of_a7_with_pedal_held_notes():
    # Sample ballad at 0:54.7: A2, G3, A3 and C#4 sustained with the pedal plus the E4 played.
    reading = read_chord([45, 55, 57, 61, 64])
    assert reading.symbol == "A7"
    assert roles_by_name(reading) == [("A2", "R"), ("G3", "7"), ("A3", "R"), ("C#4", "3"), ("E4", "5")]


def test_roles_of_gmaj9_sharp_11():
    reading = read_chord([43, 55, 59, 62, 66, 69, 73], find_key("G major"))
    assert reading.symbol == "Gmaj9#11"
    assert reading.roles == ("R", "R", "3", "5", "7", "9", "#11")


def test_roles_of_slash_chords_follow_the_root_not_the_bass():
    assert roles_by_name(read_chord([52, 60, 67])) == [("E3", "3"), ("C4", "R"), ("G4", "5")]
    reading = read_chord([53, 55, 59, 62])
    assert reading.symbol == "G7/F"
    assert reading.roles == ("7", "R", "3", "5")


def test_roles_of_single_notes_and_intervals():
    assert read_chord([60, 72]).roles == ("R", "R")
    interval = read_chord([60, 61])
    assert interval.quality == "interval" and interval.roles == ("", "")
    assert len(read_chord([60, 64, 67]).roles) == 3


@pytest.mark.parametrize(("root", "offsets", "bass", "expected"), [
    (9, (0, 3, 7, 10), None, "Am7"),
    (9, (0, 3, 7, 10, 2), None, "Am9"),
    (9, (0, 3, 7, 2), None, "Amadd9"),
    (0, (0, 4, 7), 4, "C/E"),
    (7, (0, 4, 7, 10, 1), None, "G7b9"),
    (0, (0, 5, 7), None, "Csus4"),
    (5, (0, 4, 7, 11), 9, "Fmaj7/A"),
])
def test_chord_symbol_writes_a_chord_from_its_root_its_intervals_and_its_bass(root, offsets, bass, expected):
    assert chord_symbol(root, offsets, bass, find_key("C major")) == expected


@pytest.mark.parametrize(("root", "offsets", "bass", "expected"), [
    (9, (0, 3, 7, 2, 5), None, "Am(add9,11)"),
    (11, (0, 4, 7, 9, 5), None, "B6(add11)"),
    (7, (0, 4, 7, 2, 5), None, "G(add9,11)"),
    (2, (0, 3, 7, 5, 8), None, "Dm(add11,b13)"),
    (0, (0, 5, 7, 2), None, "Csus4(add9)"),
    (9, (0, 3, 7, 2, 5), 7, "Am(add9,11)/G"),
    (5, (0, 4, 7, 9, 2), None, "F6/9"),
])
def test_two_added_tones_or_one_after_a_number_go_in_parentheses(root, offsets, bass, expected):
    assert chord_symbol(root, offsets, bass, find_key("C major")) == expected
    parts = parse_chord_symbol(expected)
    assert parts is not None and parts.root == root
    assert parts.bass == bass and expected.endswith(parts.suffix + (f"/{expected.rsplit('/', 1)[1]}" if bass else ""))
