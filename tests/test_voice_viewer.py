"""Visor de voz (VIS-17) y pentagrama (VIS-18): barras sobre la grilla de altura, la curva original, la sílaba actual
marcada sobre su barra, la parte entera corrida de octava para entrar en la voz, la altura escrita de un instrumento
transpositor y el pentagrama fijo fuera de pantalla."""
import json

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.score.staff_frame import OffscreenStaff
from zapada.app.viewers.song_viewers import build_part_voice_notes, staff_pitch_offset
from zapada.app.viewers.time_window import window_bounds
from zapada.app.viewers.viewer_catalog import find_instrument
from zapada.app.viewers.viewer_engine import QuadFrame, SplitFrame, render_frame
from zapada.app.viewers.voice.voice_viewer import (
    OffscreenVoice,
    build_voice_notes,
    fit_voice_octave,
    line_shades,
    parse_pitch_curve,
    read_pitch_curve,
)
from zapada.errors import CodedError
from zapada.lyrics.timeline import build_lyric_lines
from zapada.works.parts import Part

WIDTH, HEIGHT = 1000, 400
NOW = 2.2
STARTS = np.array([1.0, 2.0, 3.0])
ENDS = np.array([1.8, 2.8, 3.8])
PITCHES = np.array([60, 64, 67])
LYRICS = {"verses": [{"start": 1.0, "end": 3.8, "words": [
    {"text": "la", "syllables": [{"text": "la", "start": 1.0, "end": 1.8, "interpolated": False}]},
    {"text": "luna", "syllables": [{"text": "lu", "start": 2.0, "end": 2.8, "interpolated": False},
                                   {"text": "na", "start": 3.0, "end": 3.8, "interpolated": False}]},
]}]}


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def test_the_whole_part_shifts_by_the_octaves_leaving_the_most_notes_in_range():
    assert fit_voice_octave(np.array([40, 43, 45]), 48, 72) == 1
    assert fit_voice_octave(np.array([76, 79]), 48, 72) == -1
    assert fit_voice_octave(np.array([84, 86]), 48, 72) == -2
    assert fit_voice_octave(np.array([60, 62]), 48, 72) == 0
    assert fit_voice_octave(np.array([60]), None, None) == 0
    notes = build_voice_notes(STARTS, ENDS, PITCHES - 24, find_instrument("tenor"), transpose=0)
    assert notes.octave_shift == 1 and notes.pitches.tolist() == [48, 52, 55] and notes.curve_shift == 12
    transposed = build_voice_notes(STARTS, ENDS, PITCHES, find_instrument("tenor"), transpose=2)
    assert transposed.pitches.tolist() == [62, 66, 69] and transposed.curve_shift == 2
    assert (transposed.grid_low, transposed.grid_high) == (46, 74)


def test_the_curve_is_read_with_its_gaps(tmp_path):
    curve = parse_pitch_curve({"start": 1.0, "step": 0.5, "midi": [60.0, None, 61.5, 62.0]})
    assert np.isnan(curve.midi[1]) and curve.midi[2] == 61.5
    times, values = curve.window(1.4, 2.1)
    assert times.tolist() == [1.0, 1.5, 2.0, 2.5] and len(values) == 4
    path = tmp_path / "track-lead_vocals.notes.json"
    path.write_text(json.dumps({"version": 1, "notes": [], "pedal": []}), encoding="utf-8")
    assert read_pitch_curve(path) is None
    path.write_text(json.dumps({"version": 1, "notes": [], "pitch_curve": {"step": 1}}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_pitch_curve(path)
    assert caught.value.info.code == "notes-curve-unreadable"


def voice_scene() -> OffscreenVoice:
    scene = OffscreenVoice()
    curve = parse_pitch_curve({"start": 0.0, "step": 0.05, "midi": [64.3] * 100})
    scene.set_voice(build_voice_notes(STARTS, ENDS, PITCHES, find_instrument("tenor")), curve)
    scene.set_lyrics(build_lyric_lines(LYRICS))
    scene.set_note_color(QColor(theme.ACCENT))
    scene.place_offscreen(WIDTH, HEIGHT, 1.0, NOW)
    return scene


def x_of(scene: OffscreenVoice, seconds: float) -> int:
    plot = scene.plot_rect()
    start, end = window_bounds(NOW, scene.window_seconds)
    return round(plot.left() + (seconds - start) / (end - start) * plot.width())


def is_accent(color: QColor) -> bool:
    return color.red() > 200 and 120 < color.green() < 190 and color.blue() < 90


def test_the_current_syllable_is_marked_over_its_bar():
    scene = voice_scene()
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    bar_y = round(scene.pitch_y(64))
    bar_x = x_of(scene, 2.6)
    assert is_accent(image.pixelColor(bar_x, bar_y))
    above = [image.pixelColor(x, y) for x in range(x_of(scene, 2.0), x_of(scene, 2.0) + 20)
             for y in range(bar_y - 24, bar_y - 6)]
    assert any(is_accent(color) for color in above)
    waiting = image.pixelColor(x_of(scene, 3.4), round(scene.pitch_y(67)))
    assert not is_accent(waiting) and waiting.red() > 60
    assert render_frame(QuadFrame(voice_scene()), WIDTH, HEIGHT, NOW) == image


def test_the_original_curve_and_the_lyrics_turn_off():
    scene = voice_scene()
    curve_x, curve_y = x_of(scene, 0.9), round(scene.pitch_y(64.3))
    with_curve = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    assert with_curve.pixelColor(curve_x, curve_y).red() > 150
    scene.set_curve_visible(False)
    scene.set_lyrics_visible(False)
    without = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    assert without.pixelColor(curve_x, curve_y).red() < 60
    bar_y = round(scene.pitch_y(64))
    above = [without.pixelColor(x, y) for x in range(x_of(scene, 2.0), x_of(scene, 2.0) + 20)
             for y in range(bar_y - 24, bar_y - 6)]
    assert not any(is_accent(color) for color in above)


def test_the_keyboard_lights_only_the_keys_of_the_sounding_notes():
    scene = voice_scene()
    assert scene._sounding_pitches(NOW) == frozenset({64})
    assert scene._sounding_pitches(0.5) == frozenset()
    lit = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    idle = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 0.5)
    key_y = round(scene.pitch_y(64))
    assert lit.pixelColor(8, key_y) == scene.note_color
    assert idle.pixelColor(8, key_y) == QColor(theme.KEY_WHITE)
    assert lit.pixelColor(8, round(scene.pitch_y(67))) == idle.pixelColor(8, round(scene.pitch_y(67)))


def test_the_side_by_side_frames_share_the_width_by_their_weights():
    class Solid:
        def __init__(self, color: QColor) -> None:
            self.color = color

        def paint_frame(self, painter, rect, seconds) -> None:
            painter.fillRect(rect, self.color)

    red, blue = QColor(200, 0, 0), QColor(0, 0, 200)
    image = render_frame(SplitFrame([Solid(red), Solid(blue)], [62, 38], is_vertical=False), 1000, 100, 0.0)
    assert image.pixelColor(600, 50) == red and image.pixelColor(640, 50) == blue
    assert image.pixelColor(999, 50) == blue
    with pytest.raises(ValueError):
        SplitFrame([Solid(red)], [1, 2], is_vertical=False)


def part(instrument: str) -> Part:
    return Part(track="sax", suggested_instrument=instrument, instrument=instrument, notes_source="track-sax",
                has_notes=True, reason="", stage="transcribe-track")


def test_the_written_pitch_shifts_the_staff_as_the_instrument_asks():
    assert staff_pitch_offset(part("alto-sax"), "written") == 9
    assert staff_pitch_offset(part("alto-sax"), "concert") == 0
    assert staff_pitch_offset(part("flute"), "written") == 0
    assert staff_pitch_offset(None, "written") == 0


def staff_pixels(image: QImage) -> int:
    background = image.pixelColor(2, image.height() - 2)
    return sum(1 for y in range(0, image.height(), 3) for x in range(0, image.width(), 3)
               if image.pixelColor(x, y) != background)


def test_the_fixed_staff_draws_offscreen_given_a_time():
    notes = HandNoteIndex([{"pitch": pitch, "start": 1.0, "end": 2.0, "velocity": 80, "hand": "R"}
                           for pitch in (60, 64, 67)])
    frame = OffscreenStaff()
    frame.set_source(notes, False)
    sounding = render_frame(frame, 1200, 340, 1.5)
    silent = render_frame(frame, 1200, 340, 3.0)
    assert staff_pixels(sounding) > staff_pixels(silent)
    assert render_frame(frame, 1200, 340, 1.5) == sounding


def test_a_section_in_lines_paints_each_line_with_its_tone():
    """2 coros a la vez: las barras de la línea 1 (aguda) y la 2 (grave) suenan juntas, cada una en su tono."""
    def line(pitch: int) -> HandNoteIndex:
        return HandNoteIndex([{"pitch": pitch, "start": 2.0, "end": 2.8, "velocity": 90, "hand": None}])

    notes = build_part_voice_notes(None, find_instrument("tenor"), 0, (line(67), line(60)))
    assert (notes.pitches.tolist(), notes.lines.tolist()) == ([67, 60], [1, 2])
    scene = OffscreenVoice()
    scene.set_voice(notes, None)
    scene.set_note_color(QColor(theme.ACCENT))
    scene.place_offscreen(WIDTH, HEIGHT, 1.0, NOW)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    x = x_of(scene, 2.4)
    shades = line_shades(QColor(theme.ACCENT), 2)
    assert shades[0] != shades[1]
    for pitch, shade in ((67, shades[0]), (60, shades[1])):
        color = image.pixelColor(x, round(scene.pitch_y(pitch)))
        assert abs(color.red() - shade.red()) + abs(color.green() - shade.green()) < 30, pitch


def sing_on_scene(scene: OffscreenVoice, midi: float, first: float, last: float) -> None:
    for time in np.arange(first, last, 0.05):
        scene.add_my_voice_point(float(time), midi)


def is_near(color: QColor, reference: QColor) -> bool:
    return (abs(color.red() - reference.red()) + abs(color.green() - reference.green())
            + abs(color.blue() - reference.blue()) < 110)


def has_color_near(image: QImage, scene: OffscreenVoice, seconds: float, midi: float, reference: QColor) -> bool:
    x, y = x_of(scene, seconds), round(scene.pitch_y(midi))
    return any(is_near(image.pixelColor(x, y + offset), reference) for offset in range(-4, 5))


def test_my_voice_is_green_in_tune_and_red_out_of_tune_and_turns_off():
    scene = voice_scene()
    scene.set_my_voice_visible(True)
    sing_on_scene(scene, 64.2, 2.05, 2.4)
    sing_on_scene(scene, 64.8, 2.4, 2.75)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    assert has_color_near(image, scene, 2.3, 64.2, theme.SUCCESS)
    assert has_color_near(image, scene, 2.6, 64.8, theme.DANGER)
    scene.set_my_voice_visible(False)
    off = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    assert not is_near(off.pixelColor(x_of(scene, 2.3), round(scene.pitch_y(64.2))), theme.SUCCESS)


def test_my_voice_draws_in_the_octave_of_the_bar_and_computes_the_cents_off():
    scene = voice_scene()
    shown, cents = scene.my_voice_placement(np.array([2.5, 3.5, 0.2]), np.array([52.3, 67.0 + 12 + 0.4, 62.0]))
    assert shown[0] == pytest.approx(64.3) and cents[0] == pytest.approx(30)
    assert shown[1] == pytest.approx(67.4) and cents[1] == pytest.approx(40)
    assert np.isnan(cents[2])


def test_my_voice_breaks_at_silences_and_starts_a_new_take_on_a_jump_back():
    scene = voice_scene()
    scene.set_my_voice_visible(True)
    sing_on_scene(scene, 64.0, 2.05, 2.3)
    scene.add_my_voice_point(2.35, float("nan"))
    sing_on_scene(scene, 64.0, 2.4, 2.7)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    assert has_color_near(image, scene, 2.15, 64.0, theme.SUCCESS)
    assert not has_color_near(image, scene, 2.33, 64.0, theme.SUCCESS)
    scene.add_my_voice_point(0.5, 64.0)
    assert len(scene._my_voice_times) == 1
