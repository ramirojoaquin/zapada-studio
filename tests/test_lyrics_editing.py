"""Letra elegida y corregida a mano (COMP-16 y COMP-17): ventanas de alineación, documentos y edición con deshacer."""
import copy

import pytest

from zapada.errors import CodedError
from zapada.lyrics.document import LyricsHeader, build_lyrics_document
from zapada.lyrics.editing import LyricsEditSession, has_pending_realign, verse_text
from zapada.lyrics.provided import (
    alignment_segments,
    build_provided_document,
    build_provided_verse_document,
    group_words_by_line,
)
from zapada.lyrics.sources import SOURCE_LRC, SOURCE_PASTED, ProvidedLine, ProvidedLyrics

HEADER = LyricsHeader("es", "fixed", None, "m", "c", 20.0, source=SOURCE_LRC)


def aligned_words(texts, start=1.0):
    return [{"text": text, "start": start + index * 0.5, "end": start + index * 0.5 + 0.4, "score": 0.9, "chars": []}
            for index, text in enumerate(texts)]


def make_session():
    header = LyricsHeader("es", "fixed", None, "m", "c", 20.0)
    return LyricsEditSession(build_lyrics_document(aligned_words(["hola", "mundo", "cruel", "de", "nuevo"]), header,
                                                   "x"))


def test_segments_follow_the_timed_lines_or_cover_the_whole_voice():
    synced = ProvidedLyrics(SOURCE_LRC, (ProvidedLine("uno", 1.0), ProvidedLine("dos", 4.0)))
    segments = alignment_segments(synced, 20.0)
    assert segments[0] == {"text": "uno", "start": 1.0, "end": 4.0} and segments[1]["end"] == 14.0
    plain = ProvidedLyrics(SOURCE_PASTED, (ProvidedLine("uno"), ProvidedLine("dos tres")))
    assert alignment_segments(plain, 20.0) == [{"text": "uno dos tres", "start": 0.0, "end": 20.0}]


def test_words_are_grouped_by_user_lines_or_none_when_counts_differ():
    words = aligned_words(["a", "b", "c"])
    assert group_words_by_line(words, ["a b", "c"]) == [words[:2], words[2:]]
    assert group_words_by_line(words, ["a b c d"]) is None


def test_provided_document_keeps_the_user_verses():
    provided = ProvidedLyrics(SOURCE_LRC, (ProvidedLine("hola mundo", 1.0), ProvidedLine("adiós", 3.0)))
    document = build_provided_document(provided, aligned_words(["hola", "mundo", "adiós"]), HEADER, "model")
    assert [verse_text(verse) for verse in document["verses"]] == ["hola mundo", "adiós"]
    assert document["source"] == SOURCE_LRC and document["alignment"] == "word" and document["is_edited"] is False


def test_verse_document_needs_timed_lines():
    provided = ProvidedLyrics(SOURCE_LRC, (ProvidedLine("hola mundo", 1.0), ProvidedLine("adiós", 3.0)))
    document = build_provided_verse_document(provided, HEADER)
    assert document["alignment"] == "verse" and document["verses"][0]["end"] == 3.0
    with pytest.raises(CodedError) as error:
        build_provided_verse_document(ProvidedLyrics(SOURCE_PASTED, (ProvidedLine("a"),)), HEADER)
    assert error.value.info.code == "lyrics-text-needs-timing"


def test_text_edit_keeps_times_when_the_words_stay_and_flags_a_realign_when_not():
    session = make_session()
    original_start = session.verses[0]["words"][0]["start"]
    assert session.set_verse_text(0, "hola mundo feliz de nuevo")
    assert session.verses[0]["words"][0]["start"] == original_start and has_pending_realign(session.document)
    assert session.is_edited
    assert not session.set_verse_text(0, "hola mundo feliz de nuevo")
    assert session.set_verse_text(0, "uno dos")
    assert len(session.verses[0]["words"]) == 2
    assert session.set_verse_text(0, "  ") and session.verses == []


def test_move_resize_and_word_move_adjust_the_verse():
    session = make_session()
    start, end = session.verse_span(0)
    assert session.move_verse(0, 5.0) and session.verse_span(0)[0] == 5.0
    assert session.verse_span(0)[1] - 5.0 == pytest.approx(end - start)
    assert session.resize_verse(0, 5.0, 7.0) and session.verse_span(0) == (5.0, 7.0)
    assert not session.move_verse(0, 5.0)
    assert session.move_word(0, 4, 9.0) and session.verses[0]["words"][4]["start"] == 9.0
    assert session.verse_span(0)[1] >= 9.0


def test_merge_and_split_verses():
    session = make_session()
    count = len(session.verses)
    assert session.split_verse(0, 2) and len(session.verses) == count + 1
    assert [verse_text(verse) for verse in session.verses][:2] == ["hola mundo", "cruel de nuevo"]
    assert not session.split_verse(0, 0)
    assert session.merge_with_next(0) and len(session.verses) == count
    assert not session.merge_with_next(count - 1)


def test_undo_returns_to_the_original_document():
    session = make_session()
    original = copy.deepcopy(session.document)
    session.set_verse_text(0, "hola mundo feliz de nuevo")
    session.move_verse(0, 3.0)
    session.split_verse(0, 2)
    while session.undo():
        pass
    assert session.document == original and not session.can_undo


def test_realign_window_and_applying_the_aligned_words():
    session = make_session()
    session.set_verse_text(0, "hola mundo feliz de nuevo")
    text, start, end = session.realign_window(0)
    assert text == "hola mundo feliz de nuevo" and start == 0.0 and end <= 20.0
    assert session.apply_realigned_words(0, aligned_words(text.split(), 2.0))
    assert not has_pending_realign(session.document) and session.verses[0]["start"] == 2.0
    assert not session.apply_realigned_words(0, [])
