"""The single rule for the lines to show (docs/formats.md, "Lyrics"): tiny verses are joined with their neighbor and
lines that are too long are split, the same for the karaoke, the voice viewer and the video export."""
import pytest
from PySide6.QtWidgets import QApplication

from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.app.viewers.voice.karaoke import OffscreenKaraoke
from zapada.lyrics.timeline import LONG_LINE_WORDS, build_lyric_lines, current_line_index


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def word(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end, "score": None,
            "syllables": [{"text": text, "start": start, "end": end, "interpolated": False}]}


def verse(*words: tuple[str, float, float]) -> dict:
    return {"start": words[0][1], "end": words[-1][2], "words": [word(*parts) for parts in words]}


def texts(verses: list[dict]) -> list[str]:
    return [line.text for line in build_lyric_lines({"verses": verses})]


# Verses as Whisper cut them badly: "My" alone and a 12-word line.
REAL_VERSES = [
    verse(("it", 3.776, 3.836), ("looks", 3.876, 4.056), ("clear", 4.096, 4.276), ("and", 4.316, 4.636),
          ("never", 4.696, 4.776), ("looks", 4.816, 4.996), ("bad.", 5.056, 5.396)),
    verse(("My", 5.756, 5.936)),
    verse(("boat", 6.056, 6.336), ("crossed", 6.356, 6.636), ("the", 6.716, 6.816), ("river", 6.856, 7.156),
          ("like", 7.196, 7.377), ("a", 7.417, 7.497), ("lighthouse", 7.557, 7.877), ("far", 7.917, 8.157),
          ("away,", 8.217, 8.577), ("for", 8.617, 8.857), ("all", 8.937, 9.057), ("that", 9.097, 9.237)),
    verse(("was", 9.377, 10.197), ("and", 10.237, 10.337), ("is.", 10.437, 11.117)),
]


def test_my_joins_with_boat_and_the_long_line_splits_at_the_comma():
    lines = build_lyric_lines({"verses": REAL_VERSES})
    assert [line.text for line in lines] == [
        "it looks clear and never looks bad.", "My boat crossed the river", "like a lighthouse far away,",
        "for all that", "was and is."]
    assert lines[1].start == 5.756
    assert max(len(line.text.split()) for line in lines) <= LONG_LINE_WORDS
    assert lines[current_line_index(lines, 6.0)].text == "My boat crossed the river"


def test_the_tiny_verse_goes_to_the_neighbor_with_the_smaller_gap():
    assert texts([verse(("one", 0.0, 1.0), ("two", 1.1, 2.0), ("three", 2.1, 3.0)), verse(("And", 3.2, 3.4)),
                  verse(("four", 3.45, 4.0), ("five", 4.1, 5.0), ("six", 5.1, 6.0))]) == [
        "one two three", "And four five six"]
    assert texts([verse(("one", 0.0, 1.0), ("two", 1.1, 2.0), ("three", 2.1, 3.0)), verse(("And", 3.05, 3.2)),
                  verse(("four", 3.9, 4.5), ("five", 4.6, 5.0), ("six", 5.1, 6.0))]) == [
        "one two three And", "four five six"]


def test_it_does_not_join_with_a_gap_of_0_35_or_more_or_across_a_period():
    far = [verse(("one", 0.0, 1.0), ("two", 1.1, 2.0), ("three", 2.1, 3.0)), verse(("Hello", 3.4, 3.6)),
           verse(("four", 4.5, 5.0), ("five", 5.1, 6.0), ("six", 6.1, 7.0))]
    assert texts(far) == ["one two three", "Hello", "four five six"]
    after_period = [verse(("one", 0.0, 1.0), ("two", 1.1, 2.0), ("end.", 2.1, 3.0)), verse(("The", 3.02, 3.2)),
                    verse(("ball", 3.3, 4.0), ("goes", 4.1, 5.0), ("up", 5.1, 6.0))]
    assert texts(after_period) == ["one two end.", "The ball goes up"]


def test_a_verse_short_in_time_but_with_more_than_2_words_also_joins():
    quick = verse(("a", 3.0, 3.1), ("b", 3.15, 3.25), ("c", 3.3, 3.4))
    previous = verse(("one", 0.0, 1.0), ("two", 1.1, 2.0), ("three", 2.1, 2.9))
    assert texts([previous, quick]) == ["one two three a b c"]


def test_a_long_line_splits_at_the_largest_gap_if_there_is_no_comma():
    names = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
    words = [(name, index * 0.3 + (0.1 if index >= 5 else 0.0), index * 0.3 + 0.25 + (0.1 if index >= 5 else 0.0))
             for index, name in enumerate(names)]
    lines = build_lyric_lines({"verses": [verse(*words)]})
    assert [line.text for line in lines] == ["one two three four five", "six seven eight nine ten"]
    assert lines[0].end <= lines[1].start


def test_a_line_long_in_time_is_split_and_one_with_few_words_is_not():
    slow = [(name, index * 1.0, index * 1.0 + 0.9) for index, name in enumerate(["a", "b", "c", "d", "e", "f"])]
    assert texts([verse(*slow)]) == ["a b c", "d e f"]
    held = [("all", 0.0, 0.2), ("that", 0.3, 0.5), ("was", 0.6, 1.5), ("and", 1.6, 1.7), ("is.", 1.8, 6.0)]
    assert texts([verse(*held)]) == ["all that was and is."]


def test_a_lone_verse_without_neighbors_stays_as_it_is():
    assert texts([verse(("Gloria", 1.0, 2.0))]) == ["Gloria"]


def test_the_karaoke_shows_my_boat_crossed_the_river_on_a_single_line():
    scene = OffscreenKaraoke()
    scene.set_lines(build_lyric_lines({"verses": REAL_VERSES}))
    frame = render_frame(QuadFrame(scene), 900, 360, 6.0, background=scene.clear_color())
    assert frame.width() == 900
    current = scene.lines[current_line_index(scene.lines, 6.0)]
    assert current.text == "My boat crossed the river"
    pieces = scene.visible_pieces(1.0)
    middle = min((piece.baseline for piece in pieces), key=lambda baseline: abs(baseline - 180))
    center = {piece.text for piece in pieces if piece.baseline == middle}
    assert center == {"My", "boat", "crossed", "the", "river"}
