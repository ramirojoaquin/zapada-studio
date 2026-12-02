import json

import pytest

from zapada.lyrics.document import build_lyrics_document, build_word_syllables, fill_verse_syllables, write_lyrics_document


def chars_for(text, start, step):
    """Letras con tiempo propio, una por una, a partir de `start` cada `step` segundos."""
    return [{"char": char, "start": round(start + index * step, 3), "end": round(start + (index + 1) * step, 3)}
            for index, char in enumerate(text)]


def timed_word(text, start, step, score=0.9):
    end = start + len(text) * step
    return {"text": text, "start": start, "end": end, "score": score, "chars": chars_for(text, start, step)}


def test_syllables_take_the_time_of_their_letters():
    syllables = build_word_syllables(timed_word("casa", 1.0, 0.1), "es")
    assert [(item["text"], item["start"], item["interpolated"]) for item in syllables] == [
        ("ca", 1.0, False), ("sa", 1.2, False)]


def test_syllables_without_letter_times_are_interpolated_inside_the_word():
    word = {"text": "casa", "start": 1.0, "end": 2.0, "score": None, "chars": []}
    syllables = build_word_syllables(word, "es")
    assert [(item["start"], item["end"], item["interpolated"]) for item in syllables] == [
        (1.0, 1.5, True), (1.5, 2.0, True)]


def test_syllable_end_fills_until_the_next_syllable():
    verse = [timed_word("casa", 1.0, 0.1)]
    verse[0]["syllables"] = build_word_syllables(verse[0], "es")
    fill_verse_syllables(verse)
    assert [syllable["end"] for syllable in verse[0]["syllables"]] == [1.2, 1.4]


def test_fill_is_capped_at_one_and_a_half_seconds():
    word = {"text": "ca-sa", "start": 0.0, "end": 0.0, "score": None, "chars": []}
    verse = [{"text": "ca", "start": 0.0, "end": 0.1, "interpolated": False},
             {"text": "sa", "start": 10.0, "end": 10.1, "interpolated": False}]
    entry = {**word, "syllables": verse}
    fill_verse_syllables([entry])
    assert verse[0]["end"] == 1.5


def test_last_syllable_of_a_verse_lasts_at_least_its_minimum():
    entry = {"text": "sí", "start": 0.0, "end": 0.0, "score": None,
             "syllables": [{"text": "sí", "start": 2.0, "end": 2.05, "interpolated": False}]}
    fill_verse_syllables([entry])
    assert entry["syllables"][0]["end"] == 2.12


def test_word_without_timing_keeps_null_times():
    syllables = build_word_syllables({"text": "hola", "start": None, "end": None, "chars": []}, "es")
    assert all(item["start"] is None and item["end"] is None for item in syllables)


def test_other_languages_use_one_syllable_per_word():
    syllables = build_word_syllables(timed_word("hello", 0.0, 0.1), "en")
    assert [item["text"] for item in syllables] == ["hello"]


def test_letter_times_must_match_the_word_letters():
    word = {"text": "casa", "start": 0.0, "end": 1.0, "chars": chars_for("cas", 0.0, 0.1)}
    with pytest.raises(ValueError):
        build_word_syllables(word, "es")


def test_document_groups_words_into_verses_with_their_times():
    words = [timed_word("Me", 0.0, 0.1), timed_word("dice.", 0.3, 0.1), timed_word("Sí", 5.0, 0.1)]
    document = build_lyrics_document(words, "es", "detected", 0.9, "large-v3", "int8_float16", 12.34)
    assert document["version"] == 1
    assert document["language"] == "es" and document["language_source"] == "detected"
    assert document["language_confidence"] == 0.9
    assert document["duration_seconds"] == 12.3
    assert [[word["text"] for word in verse["words"]] for verse in document["verses"]] == [["Me", "dice."], ["Sí"]]
    assert document["verses"][0]["start"] == 0.0
    assert document["verses"][0]["end"] == 0.8
    assert document["verses"][1]["start"] == 5.0


def test_document_is_written_atomically_and_reads_back(tmp_path):
    document = build_lyrics_document([timed_word("Hola", 0.0, 0.1)], "es", "fixed", None, "large-v3", "int8_float16", 1.0)
    target = tmp_path / "lyrics" / "lyrics.json"
    write_lyrics_document(target, document)
    assert json.loads(target.read_text(encoding="utf-8")) == document
    assert not target.with_suffix(".json.tmp").exists()
