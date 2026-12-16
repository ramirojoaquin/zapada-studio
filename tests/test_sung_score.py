"""The sung score of the synthetic voice (variant A): each syllable keeps its time, its pitches come from the lead
vocals notes under it, and the phonemizer follows the language of the lyrics."""
from __future__ import annotations

import pytest

from zapada.singing.phonemizers import phonemizer_for
from zapada.singing.sung_score import (
    HIGHEST_PITCH,
    LOWEST_PITCH,
    MELISMA_LYRIC,
    Syllable,
    build_sung_score,
    clean_syllable,
    read_syllables,
    split_syllable,
)


def note(pitch: int, start: float, end: float) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": 80}


def timeline(score) -> list[tuple[str, int, float, float]]:
    return [(sung.lyric, sung.pitch, round(sung.start, 3), round(sung.end, 3)) for sung in score.notes]


def test_a_syllable_keeps_its_time_and_takes_the_pitch_under_it():
    score = build_sung_score([Syllable("la", 1.0, 1.5)], [note(64, 0.9, 1.6)])
    assert timeline(score) == [("la", 64, 1.0, 1.5)]
    assert (score.melisma_count, score.nearest_note_syllables, score.dropped_notes) == (0, 0, 0)


def test_several_pitches_under_one_syllable_are_a_melisma():
    score = build_sung_score([Syllable("sol", 2.0, 3.0)],
                             [note(60, 2.0, 2.4), note(62, 2.4, 2.7), note(64, 2.7, 3.0)])
    assert timeline(score) == [("sol", 60, 2.0, 2.4), (MELISMA_LYRIC, 62, 2.4, 2.7), (MELISMA_LYRIC, 64, 2.7, 3.0)]
    assert score.melisma_count == 2


def test_a_passing_pitch_too_short_to_sing_joins_the_one_before_it():
    score = build_sung_score([Syllable("mi", 0.0, 1.0)], [note(60, 0.0, 0.5), note(61, 0.5, 0.55),
                                                          note(62, 0.55, 1.0)])
    assert [sung.pitch for sung in score.notes] == [60, 62]


def test_a_short_gap_to_the_next_syllable_closes_and_a_long_one_stays_silent():
    syllables = [Syllable("a", 0.0, 0.5), Syllable("mor", 0.7, 1.0), Syllable("sí", 2.0, 2.5)]
    score = build_sung_score(syllables, [note(60, 0.0, 0.5), note(62, 0.7, 1.0), note(64, 2.0, 2.5)])
    assert timeline(score) == [("a", 60, 0.0, 0.7), ("mor", 62, 0.7, 1.0), ("sí", 64, 2.0, 2.5)]


def test_a_syllable_without_a_note_takes_the_nearest_one():
    score = build_sung_score([Syllable("la", 0.0, 0.5), Syllable("ra", 3.0, 3.4)],
                             [note(60, 0.0, 0.5), note(67, 4.0, 4.5)])
    assert timeline(score) == [("la", 60, 0.0, 0.5), ("ra", 67, 3.0, 3.4)]
    assert score.nearest_note_syllables == 1


def test_a_note_without_a_syllable_is_not_sung():
    score = build_sung_score([Syllable("oh", 0.0, 0.5)], [note(60, 0.0, 0.5), note(72, 5.0, 6.0)])
    assert timeline(score) == [("oh", 60, 0.0, 0.5)]
    assert score.dropped_notes == 1


def test_transcription_noise_and_an_empty_input_give_nothing_to_sing():
    assert build_sung_score([Syllable("la", 0.0, 0.5)], [note(60, 0.0, 0.02)]).notes == ()
    assert build_sung_score([], [note(60, 0.0, 1.0)]).notes == ()


def test_a_pitch_outside_the_voice_moves_by_octaves_into_its_range():
    score = build_sung_score([Syllable("do", 0.0, 0.5), Syllable("re", 0.5, 1.0)],
                             [note(30, 0.0, 0.5), note(90, 0.5, 1.0)])
    assert [sung.pitch for sung in score.notes] == [42 + 12, 90 - 12]
    assert all(LOWEST_PITCH <= sung.pitch <= HIGHEST_PITCH for sung in score.notes)
    assert score.shifted_notes == 2


def test_overlapping_syllables_never_overlap_in_the_score():
    score = build_sung_score([Syllable("la", 0.0, 0.8), Syllable("li", 0.6, 1.2)],
                             [note(60, 0.0, 0.8), note(62, 0.6, 1.2)])
    assert all(first.end <= second.start for first, second in zip(score.notes, score.notes[1:], strict=False))
    assert [sung.lyric for sung in score.notes if not sung.is_melisma] == ["la", "li"]
    assert score.notes[0].lyric == "la" and all(sung.end > sung.start for sung in score.notes)


@pytest.mark.parametrize(("text", "language", "expected"), [
    ("¡Hola,", "es", "hola"), ("L'amore", "it", "l'amore"), ("'bout", "en", "bout"), ("123", "es", ""),
    ("Ça", "fr", "ça"), ("愛してる", "ja", "愛してる")])
def test_the_syllable_text_keeps_only_what_the_phonemizer_reads(text, language, expected):
    assert clean_syllable(text, language) == expected


def test_a_word_in_chinese_or_japanese_is_sung_one_character_per_note():
    pieces = split_syllable(Syllable("きゃく", 1.0, 2.0), "ja")
    assert [(piece.text, piece.start, piece.end) for piece in pieces] == [("きゃ", 1.0, 1.5), ("く", 1.5, 2.0)]
    assert split_syllable(Syllable("canto", 1.0, 2.0), "es") == [Syllable("canto", 1.0, 2.0)]


def test_the_syllables_come_from_the_lyrics_in_time_order():
    document = {"version": 1, "language": "es", "verses": [
        {"start": 3.0, "end": 3.5, "words": [
            {"text": "sol", "start": 3.0, "end": 3.5, "syllables": [{"text": "sol", "start": 3.0, "end": 3.5}]}]},
        {"start": 1.0, "end": 2.0, "words": [
            {"text": "Hola,", "start": 1.0, "end": 1.5, "syllables": [
                {"text": "Ho", "start": 1.0, "end": 1.2}, {"text": "la,", "start": 1.2, "end": 1.5}]},
            {"text": "¡mar!", "start": 1.6, "end": 2.0, "syllables": [{"text": "¡mar!", "start": 1.6, "end": 2.0}]}]}]}
    syllables = read_syllables(document)
    assert [syllable.text for syllable in syllables] == ["ho", "la", "mar", "sol"]
    assert syllables == sorted(syllables, key=lambda syllable: syllable.start)


@pytest.mark.parametrize(("language", "expected"), [
    ("es", "OpenUtau.Core.DiffSinger.DiffSingerSpanishPhonemizer"),
    ("en", "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer"),
    ("pt-BR", "OpenUtau.Core.DiffSinger.DiffSingerPortuguesePhonemizer"),
    ("la", "DiffSingerLatin.DiffSingerLatinPhonemizer"),
    ("ca", "DiffSingerChiakiExtra.CatalanPhonemizer"),
])
def test_the_phonemizer_follows_the_language_of_the_lyrics(language, expected):
    assert phonemizer_for(language) == expected


@pytest.mark.parametrize("language", ["pl", "nl", "", "xx"])
def test_a_language_the_voice_does_not_sing_has_no_phonemizer(language):
    assert phonemizer_for(language) is None
