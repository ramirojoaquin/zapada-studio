import pytest

from zapada.errors import CodedError
from zapada.lyrics.alignment import group_chars_into_words, words_from_alignment
from zapada.lyrics.document import read_fixed_language


def aligned_segment(text, start, step):
    """A WhisperX segment with letters aligned one at a time: `text` may carry spaces between words."""
    chars = []
    cursor = start
    for char in text:
        if char == " ":
            chars.append({"char": " "})
            continue
        chars.append({"char": char, "start": round(cursor, 3), "end": round(cursor + step, 3), "score": 0.8})
        cursor += step
    return {"start": start, "end": cursor, "chars": chars, "words": []}


def test_chars_group_into_words_without_spaces():
    chars = [{"char": "h"}, {"char": "o"}, {"char": " "}, {"char": "y"}]
    assert [[char["char"] for char in word] for word in group_chars_into_words(chars)] == [["h", "o"], ["y"]]


def test_words_take_the_time_of_their_first_and_last_timed_letter():
    words = words_from_alignment({"segments": [aligned_segment("hola mundo", 1.0, 0.1)]})
    assert [(word["text"], word["start"], word["end"]) for word in words] == [
        ("hola", 1.0, 1.4), ("mundo", 1.4, 1.9)]
    assert words[0]["chars"][0] == {"char": "h", "start": 1.0, "end": 1.1}


def test_word_without_letter_times_uses_the_word_info_of_whisperx():
    segment = aligned_segment("ab", 1.0, 0.1)
    segment["chars"] = [{"char": "a"}, {"char": "b"}]
    segment["words"] = [{"word": "ab", "start": 0.5, "end": 0.9, "score": 0.42}]
    words = words_from_alignment({"segments": [segment]})
    assert (words[0]["start"], words[0]["end"], words[0]["score"]) == (0.5, 0.9, 0.42)
    assert words[0]["chars"][0]["start"] is None


def test_score_falls_back_to_the_mean_of_the_letter_scores():
    segment = aligned_segment("ab", 0.0, 0.1)
    words = words_from_alignment({"segments": [segment]})
    assert words[0]["score"] == 0.8


def test_no_fixed_language_means_whisper_detects_it():
    assert read_fixed_language({"title": "Obra de banda"}) is None


def test_fixed_language_is_read_as_a_lowercase_code():
    assert read_fixed_language({"lyrics_language": " ES "}) == "es"


@pytest.mark.parametrize("value", ["", "   ", 3, ["es"]])
def test_invalid_fixed_language_is_an_explicit_error(value):
    with pytest.raises(CodedError) as error:
        read_fixed_language({"lyrics_language": value})
    assert error.value.info.code == "lyrics-bad-language"
