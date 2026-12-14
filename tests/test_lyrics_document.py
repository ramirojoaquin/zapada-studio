import json

import pytest

from zapada.errors import CodedError
from zapada.lyrics.document import (
    ALIGNMENT_VERSE,
    ALIGNMENT_WORD,
    LANGUAGE_DETECTED,
    LANGUAGE_FIXED,
    LyricsHeader,
    LyricsLanguage,
    build_lyrics_document,
    build_verse_lyrics_document,
    build_word_syllables,
    ensure_edited_lyrics_can_be_replaced,
    fill_verse_syllables,
    read_alignment,
    read_lyrics_language,
    write_lyrics_document,
)

SPANISH_MODEL = "jonatasgrosman/wav2vec2-large-xlsr-53-spanish"


def header(language="es", source="detected", confidence=0.9, duration=12.34):
    return LyricsHeader(language, source, confidence, "large-v3", "int8_float16", duration)


def chars_for(text, start, step):
    """Letters with their own time, one by one, starting at `start` every `step` seconds."""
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
    document = build_lyrics_document(words, header(), SPANISH_MODEL)
    assert document["version"] == 1
    assert document["alignment"] == ALIGNMENT_WORD and document["align_model"] == SPANISH_MODEL
    assert document["language"] == "es" and document["language_source"] == "detected"
    assert document["language_confidence"] == 0.9
    assert document["duration_seconds"] == 12.3
    assert [[word["text"] for word in verse["words"]] for verse in document["verses"]] == [["Me", "dice."], ["Sí"]]
    assert document["verses"][0]["start"] == 0.0
    assert document["verses"][0]["end"] == 0.8
    assert document["verses"][1]["start"] == 5.0


def test_document_is_written_atomically_and_reads_back(tmp_path):
    document = build_lyrics_document([timed_word("Hola", 0.0, 0.1)], header("es", "fixed", None, 1.0), SPANISH_MODEL)
    target = tmp_path / "lyrics" / "lyrics.json"
    write_lyrics_document(target, document)
    assert json.loads(target.read_text(encoding="utf-8")) == document
    assert not target.with_suffix(".json.tmp").exists()


def test_without_alignment_each_whisper_segment_becomes_verses_with_its_time():
    segments = [{"text": " Dobar dan. Kako si", "start": 10.0, "end": 14.0},
                {"text": "", "start": 15.0, "end": 16.0},
                {"text": "Hvala", "start": 20.0, "end": 21.0}]
    document = build_verse_lyrics_document(segments, header("hr", duration=30.0))
    assert document["alignment"] == ALIGNMENT_VERSE and document["align_model"] is None
    assert [[word["text"] for word in verse["words"]] for verse in document["verses"]] == [
        ["Dobar", "dan."], ["Kako", "si"], ["Hvala"]]
    # 9 of the 15 letters of the segment belong to the first verse: the segment time is split by letters
    assert [(verse["start"], verse["end"]) for verse in document["verses"]] == [
        (10.0, 12.4), (12.4, 14.0), (20.0, 21.0)]


def test_without_alignment_words_and_syllables_have_no_time():
    document = build_verse_lyrics_document([{"text": "Dobar dan", "start": 1.0, "end": 2.0}], header("hr"))
    for word in document["verses"][0]["words"]:
        assert word["start"] is None and word["end"] is None and word["score"] is None
        assert all(syllable["start"] is None and syllable["interpolated"] for syllable in word["syllables"])


def test_read_alignment_tells_word_from_verse_and_defaults_to_word(tmp_path):
    target = tmp_path / "lyrics.json"
    write_lyrics_document(target, build_verse_lyrics_document([], header("hr")))
    assert read_alignment(target) == ALIGNMENT_VERSE
    write_lyrics_document(target, build_lyrics_document([timed_word("Hola", 0.0, 0.1)], header(), SPANISH_MODEL))
    assert read_alignment(target) == ALIGNMENT_WORD
    target.write_text(json.dumps({"version": 1, "verses": []}), encoding="utf-8")
    assert read_alignment(target) == ALIGNMENT_WORD
    target.write_text("{broken", encoding="utf-8")
    assert read_alignment(target) == ALIGNMENT_WORD


def test_read_lyrics_language_from_the_header(tmp_path):
    path = tmp_path / "lyrics.json"
    assert read_lyrics_language(path) is None
    write_lyrics_document(path, build_verse_lyrics_document([], header("hr", "fixed", None)))
    assert read_lyrics_language(path) == LyricsLanguage("hr", LANGUAGE_FIXED, None)
    write_lyrics_document(path, build_verse_lyrics_document([], header("es", "detected", 0.577)))
    assert read_lyrics_language(path) == LyricsLanguage("es", LANGUAGE_DETECTED, 0.577)
    path.write_text("[]", encoding="utf-8")
    assert read_lyrics_language(path) is None


@pytest.mark.parametrize("lyrics, fixed, needs_redo", [
    (LyricsLanguage("es", LANGUAGE_DETECTED, 0.9), None, False),
    (LyricsLanguage("es", LANGUAGE_DETECTED, 0.9), "es", False),
    (LyricsLanguage("es", LANGUAGE_DETECTED, 0.9), "en", True),
    (LyricsLanguage("en", LANGUAGE_FIXED, None), "en", False),
    (LyricsLanguage("en", LANGUAGE_FIXED, None), "es", True),
    (LyricsLanguage("en", LANGUAGE_FIXED, None), None, True),
])
def test_lyrics_need_redo_only_when_the_language_changes(lyrics, fixed, needs_redo):
    assert lyrics.needs_redo(fixed) is needs_redo


def write_lyrics(path, is_edited):
    document = build_lyrics_document([timed_word("hola", 1.0, 0.1)], header(), SPANISH_MODEL)
    document["is_edited"] = is_edited
    write_lyrics_document(path, document)


def test_an_edited_lyrics_is_protected_unless_replacing_is_allowed(tmp_path):
    path = tmp_path / "lyrics.json"
    write_lyrics(path, is_edited=True)
    with pytest.raises(CodedError) as error:
        ensure_edited_lyrics_can_be_replaced(path, False)
    assert error.value.info.code == "lyrics-edited-protected"
    ensure_edited_lyrics_can_be_replaced(path, True)


def test_lyrics_without_corrections_or_without_a_file_are_never_protected(tmp_path):
    ensure_edited_lyrics_can_be_replaced(tmp_path / "missing.json", False)
    path = tmp_path / "lyrics.json"
    write_lyrics(path, is_edited=False)
    ensure_edited_lyrics_can_be_replaced(path, False)
