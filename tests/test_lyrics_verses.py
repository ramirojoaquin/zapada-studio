import json
from pathlib import Path

from zapada.lyrics.verses import split_into_verses


def words(text, start, step, duration=0.3):
    return [{"text": word, "start": start + index * step, "end": start + index * step + duration}
            for index, word in enumerate(text.split())]


def texts(verses):
    return [" ".join(word["text"] for word in verse) for verse in verses]


def test_empty_list_has_no_verses():
    assert split_into_verses([]) == []


def test_cuts_after_strong_punctuation_from_whisper():
    sample = words("Ta lama ran basan, nama kadan fa zan basan. Pahava ga jaka, ha pate va le.", 0.0, 0.5)
    assert texts(split_into_verses(sample)) == [
        "Ta lama ran basan, nama kadan fa zan basan.",
        "Pahava ga jaka, ha pate va le.",
    ]


def test_comma_alone_does_not_cut():
    sample = words("a b, c d, e f", 0.0, 0.5)
    assert len(split_into_verses(sample)) == 1


def test_closing_quotes_and_parentheses_after_the_mark_still_cut():
    sample = words("¡Ajá! ¿Qué pasó? «Hola». (Sí.) fin", 0.0, 0.5)
    # "fin" is short and unclosed: it joins the previous verse (the pause is under 3 s)
    assert texts(split_into_verses(sample)) == ["¡Ajá!", "¿Qué pasó?", "«Hola».", "(Sí.) fin"]


def test_cuts_at_a_real_pause_without_punctuation():
    sample = words("a b c d", 0.0, 0.5) + words("e f", 10.0, 0.5)
    assert [len(verse) for verse in split_into_verses(sample)] == [4, 2]


def test_short_gap_does_not_cut():
    sample = words("a b", 0.0, 0.5) + words("c", 1.3, 0.5)
    assert [len(verse) for verse in split_into_verses(sample)] == [3]


def test_long_verse_is_cut_at_its_longest_pause_never_inside_a_word():
    text = "uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce"
    sample = words(text, 0.0, 0.4)
    # a silence of 0.7 s (under the pause that splits a verse) before "ocho": the longest pause of the verse
    for word in sample[7:]:
        word["start"] += 0.3
        word["end"] += 0.3
    verses = split_into_verses(sample, max_words=12)
    assert texts(verses) == ["uno dos tres cuatro cinco seis siete", "ocho nueve diez once doce trece catorce"]


def test_long_verse_without_gaps_is_cut_in_the_middle():
    sample = words("a b c d e f g h i j", 0.0, 0.4, duration=0.4)
    assert [len(verse) for verse in split_into_verses(sample, max_words=6)] == [5, 5]


def test_verse_longer_than_the_limit_is_split_until_it_fits():
    sample = words(" ".join(["palabra"] * 30), 0.0, 0.4, duration=0.4)
    verses = split_into_verses(sample, max_words=12)
    assert all(len(verse) <= 12 for verse in verses)
    assert sum(len(verse) for verse in verses) == 30


def test_words_without_times_do_not_cut():
    sample = [{"text": "a", "start": None, "end": None}, {"text": "b", "start": 50.0, "end": 51.0}]
    assert [len(verse) for verse in split_into_verses(sample)] == [2]


def test_one_sentence_per_verse_when_the_song_has_them():
    # Phrases of a song with punctuation: no phrase is cut in half.
    text = "Be mu se nenken haden, fen haze. Pe he ve genme jentin ta linminrin pabisini, kidi kafin zí."
    verses = split_into_verses(words(text, 0.0, 0.5))
    assert texts(verses) == ["Be mu se nenken haden, fen haze.",
                             "Pe he ve genme jentin ta linminrin pabisini, kidi kafin zí."]


def test_band_first_verses_from_the_real_run_do_not_cut_sentences():
    # Output of the stage on a band work (isolated voice, Whisper large-v3): each verse ends in a phrase.
    fixture = Path(__file__).parent / "fixtures" / "lyrics" / "band_first_verses.json"
    document = json.loads(fixture.read_text(encoding="utf-8"))
    verses = [" ".join(word["text"] for word in verse["words"]) for verse in document["verses"]]
    assert verses == [
        "Ta lama ran basan, nama kadan fa zan basan.",
        "Pahava ga jaka, ha pate va le fa mereva.",
        "Be va sé nenken haden, fen haze.",
        "Pe he ve genme jentin ta linminrin pabisini, pabisini, kidi kafin zí.",
        "Be va sé nenken tapin, fen tahi.",
        "Ve vite gijinhatonlon, pahakimon, pahakimon, ronpa kafin zí.",
        "Pahakimon.",
        "Ronpa, ronpa.",
    ]


def tango_words():
    """Synthetic data of the opening verse of a tango work: "Tolu" stays alone 1.84 s before "ta lama" (without
    punctuation)."""
    sample = words("Tolu", 49.33, 0.56, duration=0.56)
    sample += words("ta lama de ru bino kelu mas dena a pasu", 51.73, 0.3, duration=0.25)
    sample += words("kerdan mi tavia y han de lover", 56.87, 0.3, duration=0.25)
    return sample


def test_short_unclosed_word_joins_the_next_verse_when_the_pause_is_under_three_seconds():
    verses = split_into_verses(tango_words())
    assert texts(verses)[0].startswith("Tolu ta lama de ru bino")
    assert all(len(verse) <= 12 for verse in verses)


def test_short_unclosed_word_at_the_end_of_a_stanza_joins_the_previous_verse():
    # "nolí" arrives 0.5 s after the previous verse and 4 s before the next: end of stanza
    sample = words("Ela muro sila a la tomba.", 0.0, 0.4, duration=0.3)
    sample += words("nolí", sample[-1]["end"] + 0.5, 0.4, duration=0.3)
    sample += words("vamen", sample[-1]["end"] + 4.0, 0.4, duration=0.3)
    assert texts(split_into_verses(sample)) == ["Ela muro sila a la tomba. nolí", "vamen"]


def test_isolated_short_unclosed_word_stays_loose():
    sample = words("Ela muro sila a la tomba.", 0.0, 0.4, duration=0.3)
    sample += words("Lumo", sample[-1]["end"] + 4.0, 0.4, duration=0.3)
    sample += words("sorina de la tarma", sample[-1]["end"] + 4.0, 0.4, duration=0.3)
    assert texts(split_into_verses(sample))[1] == "Lumo"


def test_exclamation_and_period_verses_stay_loose_even_with_short_pauses():
    sample = words("¡Tamuli!", 0.0, 0.4, duration=0.3)
    sample += words("Lumo sala ti.", sample[-1]["end"] + 0.2, 0.4, duration=0.3)
    assert texts(split_into_verses(sample)) == ["¡Tamuli!", "Lumo sala ti."]
