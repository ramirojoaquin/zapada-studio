"""Lyrics over the voice notes: each syllable goes on the note that starts closest to its onset; one left over splits
the note it is sung on or joins the syllable of the nearest note."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.lyric_notes import attach_lyrics, syllable_texts


def syllable(text: str, start: float) -> dict:
    return {"text": text, "start": start, "end": start + 0.2, "interpolated": False}


def verse(*words: list[dict]) -> dict:
    return {"verses": [{"start": 0.0, "end": 9.0, "words": [{"text": "w", "syllables": word} for word in words]}]}


def test_split_words_are_joined_with_hyphens():
    document = verse([syllable("me", 1.0)], [syllable("can", 2.0), syllable("tar", 2.5)],
                     [syllable("a", 3.0), syllable("ma", 3.2), syllable("do", 3.4)])
    assert [text for _, text in syllable_texts(document)] == ["me", "can-", "-tar", "a-", "-ma-", "-do"]


def test_a_syllable_goes_on_the_closest_note_within_the_window():
    notes = [{"pitch": 60, "start": 1.0, "end": 1.4}, {"pitch": 62, "start": 1.9, "end": 2.2},
             {"pitch": 64, "start": 3.0, "end": 3.2}]
    placed, unplaced = attach_lyrics(notes, verse([syllable("la", 1.95)], [syllable("sol", 3.1)]))
    assert [note.get("lyric") for note in placed] == [None, "la", "sol"]
    assert unplaced == 0


def test_a_syllable_sung_inside_a_long_note_splits_it():
    notes = [{"pitch": 60, "start": 1.0, "end": 2.0}]
    placed, unplaced = attach_lyrics(notes, verse([syllable("a", 1.0)], [syllable("mor", 1.5)]))
    assert [(note["start"], note["end"], note.get("lyric")) for note in placed] == [(1.0, 1.5, "a"), (1.5, 2.0, "mor")]
    assert unplaced == 0


def test_syllables_faster_than_the_notes_share_one_and_far_ones_are_counted():
    notes = [{"pitch": 60, "start": 1.0, "end": 1.1}]
    document = verse([syllable("de", 1.0)], [syllable("mi", 1.05)], [syllable("can", 1.08), syllable("to", 1.09)],
                     [syllable("c", 8.0)])
    placed, unplaced = attach_lyrics(notes, document)
    assert [note.get("lyric") for note in placed] == ["de\u203fmi\u203fcanto"]
    assert unplaced == 1


def test_syllables_without_time_are_skipped():
    document = verse([{"text": "x", "start": None, "end": None, "interpolated": True}])
    assert syllable_texts(document) == []
