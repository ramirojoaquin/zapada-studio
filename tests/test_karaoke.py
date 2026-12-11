"""Karaoke (LYR-06, LYR-07): la letra con todos sus tiempos (también la de una letra por versos, sin tiempo por
palabra), la línea actual en el centro con el desplazamiento suave que sale solo del tiempo, la sílaba que se pinta
mientras se canta, y el aspecto con sus límites guardado en los ajustes."""
import json

import numpy as np
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.settings import AppSettings
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.app.viewers.voice.karaoke import OffscreenKaraoke, line_opacity, scroll_position
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle, style_with
from zapada.errors import CodedError
from zapada.lyrics.timeline import build_lyric_lines, current_line_index, read_lyric_lines, syllable_fill

WIDTH, HEIGHT = 900, 360


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def syllable(text: str, start, end, interpolated: bool = False) -> dict:
    return {"text": text, "start": start, "end": end, "interpolated": interpolated}


def verse(start, end, words: list[list[dict]]) -> dict:
    return {"start": start, "end": end, "words": [
        {"text": "".join(part["text"] for part in parts), "start": parts[0]["start"], "end": parts[-1]["end"],
         "score": None, "syllables": parts} for parts in words]}


DOCUMENT = {"version": 1, "verses": [
    verse(1.0, 3.0, [[syllable("Me", 1.0, 1.4)], [syllable("di", 1.5, 1.9), syllable("ce", 2.0, 3.0)]]),
    verse(4.0, 6.0, [[syllable("can", 4.0, 4.8), syllable("tar", 5.0, 6.0)]]),
    verse(7.0, 9.0, [[syllable("hoy", 7.0, 9.0)]]),
    verse(10.0, 12.0, [[syllable("sa", 10.0, 11.0), syllable("le", 11.0, 12.0)]]),
]}


def test_the_lines_keep_times_and_words():
    lines = build_lyric_lines(DOCUMENT)
    assert [line.text for line in lines] == ["Me dice", "cantar", "hoy", "sale"]
    assert [(line.start, line.end) for line in lines] == [(1.0, 3.0), (4.0, 6.0), (7.0, 9.0), (10.0, 12.0)]
    assert [part.is_word_start for part in lines[0].syllables] == [True, True, False]


def test_lyrics_by_verses_split_the_verse_by_letters():
    document = {"alignment": "verse", "verses": [
        verse(10.0, 14.0, [[syllable("ca", None, None, True), syllable("sa", None, None, True)],
                           [syllable("roja", None, None, True)], [syllable("y", None, None, True)]]),
        {"start": None, "end": None, "words": [
            {"text": word, "syllables": [syllable(word, None, None, True)]} for word in ("hola", "que", "tal")]},
        verse(20.0, 21.5,
              [[syllable("fin", 20.0, 20.5)], [syllable("del", 20.6, 21.0)], [syllable("juego", 21.1, 21.5)]]),
    ]}
    lines = build_lyric_lines(document)
    first = lines[0].syllables
    assert [time for part in first for time in (part.start, part.end)] == pytest.approx(
        [10.0 + 4 * cut / 9 for cut in (0, 2, 2, 4, 4, 8, 8, 9)])
    assert all(part.is_interpolated for part in first)
    assert (lines[1].start, lines[1].end) == pytest.approx((14.0, 20.0))
    assert lines[1].syllables[0].start == pytest.approx(14.0)


def test_untimed_syllables_in_the_middle_are_spread_between_their_neighbors():
    document = {"verses": [verse(1.0, 4.0, [[syllable("a", 1.0, 1.5), syllable("bb", None, None, True),
                                             syllable("c", 3.5, 4.0)]])]}
    middle = build_lyric_lines(document)[0].syllables[1]
    assert (middle.start, middle.end) == pytest.approx((1.5, 3.5))


def test_broken_lyrics_give_an_error_with_a_code(tmp_path):
    path = tmp_path / "lyrics.json"
    assert read_lyric_lines(path) == []
    path.write_text(json.dumps({"verses": "nada"}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_lyric_lines(path)
    assert caught.value.info.code == "lyrics-unreadable"


def test_the_current_line_is_the_last_started_and_the_syllable_fills_up_to_its_end():
    lines = build_lyric_lines(DOCUMENT)
    assert current_line_index(lines, 0.5) == -1
    assert current_line_index(lines, 4.0) == 1
    assert current_line_index(lines, 6.5) == 1
    part = lines[1].syllables[0]
    assert syllable_fill(part, 3.9) == 0.0
    assert syllable_fill(part, 4.4) == pytest.approx(0.5)
    assert syllable_fill(part, 4.9) == 1.0


def test_the_scroll_is_smooth_and_comes_only_from_time():
    lines = build_lyric_lines(DOCUMENT)
    assert scroll_position(lines, 0.5) == (-1, -1.0)
    assert scroll_position(lines, 4.0) == (1, pytest.approx(0.0))
    current, middle = scroll_position(lines, 4.25)
    assert current == 1 and 0.5 < middle < 1.0
    assert scroll_position(lines, 4.6) == (1, pytest.approx(1.0))
    assert line_opacity(-1.0, 1, 2) == 1.0 and line_opacity(-2.0, 1, 2) == 0.0
    assert line_opacity(2.0, 1, 2) == 1.0 and line_opacity(2.5, 1, 2) == pytest.approx(0.5)
    assert line_opacity(3.0, 1, 2) == 0.0


def colored_rows(image: QImage, color: QColor, top: int = 0, bottom: int = HEIGHT) -> np.ndarray:
    """Las filas entre `top` y `bottom` con algún píxel parecido a `color` (el texto antialiasado varía unos pocos
    valores)."""
    rows = []
    for y in range(top, bottom):
        for x in range(0, image.width(), 2):
            pixel = image.pixelColor(x, y)
            if (abs(pixel.red() - color.red()) + abs(pixel.green() - color.green())
                    + abs(pixel.blue() - color.blue()) < 40):
                rows.append(y)
                break
    return np.array(rows)


def colored_count(image: QImage, color: QColor) -> int:
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if (abs(pixel.red() - color.red()) + abs(pixel.green() - color.green())
                    + abs(pixel.blue() - color.blue()) < 40):
                count += 1
    return count


def karaoke_frame(seconds: float, style: KaraokeStyle = KaraokeStyle()) -> QImage:
    scene = OffscreenKaraoke()
    scene.set_lines(build_lyric_lines(DOCUMENT))
    scene.set_style(style)
    return render_frame(QuadFrame(scene), WIDTH, HEIGHT, seconds, background=scene.clear_color())


def test_the_current_line_stays_centered_and_the_syllable_advances():
    style = KaraokeStyle()
    early, late = karaoke_frame(4.6), karaoke_frame(5.5)
    unsung = colored_rows(early, QColor(style.unsung_color))
    assert len(unsung) and abs((unsung.min() + unsung.max()) / 2 - HEIGHT / 2) < 8
    fill = QColor(style.fill_color)
    assert colored_count(late, fill) > colored_count(early, fill) > 0
    assert len(colored_rows(early, QColor(style.past_color), bottom=HEIGHT // 2 - 20))
    assert len(colored_rows(early, QColor(style.upcoming_color), top=HEIGHT // 2 + 20))
    assert render_frame(QuadFrame(OffscreenKaraoke()), WIDTH, HEIGHT, 4.6).size().width() == WIDTH
    assert karaoke_frame(4.6) == early


def test_without_lines_before_or_after_only_the_current_one_remains():
    style = KaraokeStyle(lines_before=0, lines_after=0)
    image = karaoke_frame(4.6, style)
    assert not len(colored_rows(image, QColor(style.past_color), bottom=HEIGHT // 2 - 20))
    assert not len(colored_rows(image, QColor(style.upcoming_color), top=HEIGHT // 2 + 20))
    assert image.pixelColor(2, 2) == QColor(style.background_color)


def test_the_style_respects_its_limits_and_is_saved_in_the_settings(tmp_path):
    style = style_with(KaraokeStyle(), "lines_before", 9)
    assert style.lines_before == 3
    assert style_with(style, "current_size", 5).current_size == 12
    assert style_with(style, "fill_color", "rojo") == style
    assert style_with(style, "fill_color", "#FF0000").fill_color == "#ff0000"
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings = AppSettings(store)
    assert settings.karaoke_style == KaraokeStyle()
    changed = KaraokeStyle(2, 4, 40, 20, "#ff0000", "#eeeeee", "#111111", "#222222", "#000000")
    settings.karaoke_style = changed
    store.sync()
    assert AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)).karaoke_style == changed
    store.setValue("karaoke/other_size", "mucho")
    store.setValue("karaoke/lines_after", 99)
    assert settings.karaoke_style.other_size == 18 and settings.karaoke_style.lines_after == 4
