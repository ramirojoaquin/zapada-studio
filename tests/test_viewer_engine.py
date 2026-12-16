"""Viewer engine: an off-screen frame, given a time, without a window and always the same; the QPainter count
follows the shader's; the tablature puts each note on a string and fret that sound it and shifts the octave of what
does not fit."""
import numpy as np
import pytest
from gpu_raster import rasterize
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.approach_cues import UPCOMING, CueMode
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.falling_roll import OffscreenFallingRoll
from zapada.app.viewers.piano.keyboard import OffscreenKeyboard, visual_palette
from zapada.app.viewers.piano.piano_roll import HEADER_HEIGHT, KEYBOARD_WIDTH, OffscreenPianoRoll, RollLayer
from zapada.app.viewers.strings.tablature import LABEL_COLUMN_WIDTH, OffscreenTablature
from zapada.app.viewers.time_window import PLAYHEAD_FRACTION
from zapada.app.viewers.viewer_engine import (
    OffscreenImages,
    QuadFrame,
    QuadPainter,
    SplitFrame,
    render_frame,
    split_rects,
)
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.catalog import load_catalog
from zapada.instruments.tablature import build_tab_notes

NOTES = [{"pitch": 60, "start": 1.0, "end": 2.0, "velocity": 100, "hand": "R"},
         {"pitch": 48, "start": 1.5, "end": 3.0, "velocity": 90, "hand": "L"},
         {"pitch": 72, "start": 4.0, "end": 5.0, "velocity": 100, "hand": "R"}]


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def piano_frame() -> SplitFrame:
    notes = HandNoteIndex(NOTES)
    falling = OffscreenFallingRoll()
    keyboard = OffscreenKeyboard()
    for scene in (falling, keyboard):
        scene.set_palette(visual_palette())
        scene.set_notes(notes)
    return SplitFrame([QuadFrame(falling), QuadFrame(keyboard)], [3, 1], is_vertical=True)


def pixel(image: QImage, x: int, y: int) -> QColor:
    return image.pixelColor(x, y)


def test_an_offscreen_frame_depends_only_on_time():
    frame = piano_frame()
    first = render_frame(frame, 800, 400, 1.6)
    assert render_frame(frame, 800, 400, 1.6) == first
    assert render_frame(piano_frame(), 800, 400, 1.6) == first
    assert render_frame(frame, 800, 400, 4.5) != first
    assert first.size().width() == 800 and first.size().height() == 400


def test_the_frame_does_not_move_the_window_clock():
    clock = PlaybackClock()
    clock.jump(7.0)
    render_frame(piano_frame(), 400, 200, 1.6)
    assert clock.now() == 7.0


def test_the_sounding_key_is_painted_in_the_color_of_its_hand():
    image = render_frame(piano_frame(), 880, 400, 1.6)
    keyboard_top = 300
    sounding = [image.pixelColor(x, keyboard_top + 80) for x in range(0, 880, 2)]
    has_right = any(abs(color.hue() - theme.ACCENT.hue()) < 12 and color.saturation() > 120 for color in sounding)
    has_left = any(abs(color.hue() - theme.SKY.hue()) < 12 and color.saturation() > 120 for color in sounding)
    assert has_right and has_left
    silent = render_frame(piano_frame(), 880, 400, 3.5)
    assert not any(abs(silent.pixelColor(x, keyboard_top + 80).hue() - theme.ACCENT.hue()) < 12
                   and silent.pixelColor(x, keyboard_top + 80).saturation() > 120 for x in range(0, 880, 2))


def test_qpainter_follows_the_shader_math():
    """The same batch drawn by the test rasterizer (the shader count in numpy) and by QPainter."""
    keyboard = OffscreenKeyboard()
    keyboard.set_palette(visual_palette())
    keyboard.set_notes(HandNoteIndex(NOTES))
    keyboard.place_offscreen(600, 90, 1.0, 1.6)
    batch = QuadBatch()
    captured = OffscreenImages()
    keyboard.paint_scene(batch, captured)
    expected = rasterize(batch, captured.images, 600, 90, 1.0, (0.0, 0.0, 0.0, 1.0))
    painted = QImage(600, 90, QImage.Format.Format_ARGB32_Premultiplied)
    painted.fill(QColor(0, 0, 0))
    painter = QPainter(painted)
    QuadPainter().paint(painter, batch, captured.images)
    painter.end()

    def channels(image: QImage) -> np.ndarray:
        converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
        raw = np.frombuffer(converted.constBits(), dtype=np.uint8, count=converted.bytesPerLine() * converted.height())
        return raw.reshape(converted.height(), converted.bytesPerLine())[:, :converted.width() * 4].astype(float)

    difference = np.abs(channels(expected) - channels(painted))
    assert difference.mean() < 4.0
    assert np.percentile(difference, 99) < 80


def test_the_stage_stacks_two_viewers_with_the_splitter_proportion():
    rects = split_rects(QRectF(0, 0, 100, 301), [2, 1], is_vertical=True)
    assert [rect.height() for rect in rects] == [201, 100] and rects[1].top() == 201
    roll = OffscreenPianoRoll()
    roll.set_layers([RollLayer("audio", HandNoteIndex(NOTES), theme.ACCENT, True)])
    image = render_frame(SplitFrame([piano_frame(), QuadFrame(roll)], [1, 1], is_vertical=True), 600, 400, 1.6)
    assert image.height() == 400 and image.pixelColor(300, 100) != image.pixelColor(300, 300)


def test_the_roll_source_name_does_not_sit_next_to_a_cut_beat():
    """With the line of a time just past the keyboard edge, its label does not peek out next to the name of the
    source ("piano-stem 36" in a band work): the header stays empty until the next time."""
    roll = OffscreenPianoRoll()
    roll.set_layers([RollLayer("piano-stem", HandNoteIndex(NOTES), theme.ACCENT, True)])
    window_start = 36.05
    seconds = window_start + roll.window_seconds * PLAYHEAD_FRACTION
    image = render_frame(QuadFrame(roll), 800, 300, seconds)
    surface = theme.SURFACE
    header = [image.pixelColor(x, y) for x in range(KEYBOARD_WIDTH + 2, KEYBOARD_WIDTH + 40)
              for y in range(2, HEADER_HEIGHT - 2)]
    assert all(abs(color.lightness() - surface.lightness()) < 30 for color in header)


def test_the_tablature_puts_each_note_on_a_string_that_sounds_it():
    guitar = load_catalog().get("guitar")
    pitches = np.array([40, 45, 52, 55, 59, 64, 67, 71])
    starts = np.arange(len(pitches), dtype=float) * 0.5
    tab = build_tab_notes(starts, starts + 0.4, pitches, guitar)
    assert len(tab) == len(pitches) and tab.dropped == 0 and not tab.octaves.any()
    sounding = [guitar.strings[string] + fret for string, fret in zip(tab.strings, tab.frets, strict=True)]
    assert sounding == pitches.tolist()
    shifted = build_tab_notes(starts, starts + 0.4, pitches, guitar, transpose=2)
    sounding = [guitar.strings[s] + f for s, f in zip(shifted.strings, shifted.frets, strict=True)]
    assert sounding == (pitches + 2).tolist()


def test_a_bass_read_on_ukulele_shifts_the_octave():
    ukulele = load_catalog().get("ukulele")
    bass_line = np.array([28, 33, 38, 43, 40])
    starts = np.arange(len(bass_line), dtype=float)
    tab = build_tab_notes(starts, starts + 0.8, bass_line, ukulele)
    assert len(tab) == len(bass_line) and bool(tab.octaves.all())
    assert tab.octave_shift() > 0
    for string, fret, octaves, pitch in zip(tab.strings, tab.frets, tab.octaves, bass_line, strict=True):
        assert ukulele.strings[string] + fret == pitch + 12 * octaves


def test_a_chord_with_more_notes_than_strings_keeps_the_highest():
    ukulele = load_catalog().get("ukulele")
    chord = np.array([60, 64, 67, 69, 72, 76])
    tab = build_tab_notes(np.zeros(6), np.ones(6), chord, ukulele)
    assert len(tab) == 4 and tab.dropped == 2
    assert len(set(tab.strings.tolist())) == 4


def test_a_note_at_the_left_edge_of_the_tablature_does_not_cover_the_string_name():
    """The note that crosses the left edge does not overwrite the names column ("E12" in a band work) nor is left
    half drawn beside it ("2" for "12"): its tile stops being drawn on reaching the edge, and the one that enters whole
    is seen."""
    guitar = load_catalog().get("guitar")
    scene = OffscreenTablature()
    window_start = 2.0
    seconds = window_start + scene.window_seconds * PLAYHEAD_FRACTION

    def accent_columns(note_start: float) -> list[int]:
        scene.set_tab(build_tab_notes(np.array([note_start]), np.array([note_start + 0.2]), np.array([76]), guitar),
                      guitar.strings)
        image = render_frame(QuadFrame(scene), 640, 200, seconds)
        return [x for x in range(80) if any(abs(image.pixelColor(x, y).hue() - theme.ACCENT.hue()) < 12
                                            and image.pixelColor(x, y).saturation() > 120 for y in range(200))]

    assert accent_columns(window_start) == []
    inside = accent_columns(window_start + 0.2)
    assert inside and min(inside) >= LABEL_COLUMN_WIDTH


def test_the_tablature_draws_offscreen():
    guitar = load_catalog().get("guitar")
    scene = OffscreenTablature()
    pitches = np.array([40, 52, 64])
    scene.set_tab(build_tab_notes(np.array([0.5, 1.0, 1.5]), np.array([1.4, 1.9, 2.4]), pitches, guitar),
                  guitar.strings)
    frame = QuadFrame(scene)
    image = render_frame(frame, 640, 200, 1.2)
    assert render_frame(frame, 640, 200, 1.2) == image
    accent = [image.pixelColor(x, y) for x in range(0, 640, 3) for y in range(0, 200, 3)]
    assert any(abs(color.hue() - theme.ACCENT.hue()) < 12 and color.saturation() > 120 for color in accent)


def test_the_rolls_draw_the_same_notes_with_upcoming_on_and_off():
    """Upcoming only adds a cue on the drawing of an instrument: Roll and Falling never change with it."""
    roll = OffscreenPianoRoll()
    roll.set_layers([RollLayer("audio", HandNoteIndex(NOTES), theme.ACCENT, True)])
    falling = OffscreenFallingRoll()
    falling.set_palette(visual_palette())
    falling.set_notes(HandNoteIndex(NOTES))
    for scene in (roll, falling):
        frames = {}
        for mode in (CueMode.OFF, CueMode.FADE, CueMode.RING):
            UPCOMING.cue = mode
            frames[mode] = [render_frame(QuadFrame(scene), 600, 300, seconds) for seconds in (0.4, 1.6, 4.5)]
        assert frames[CueMode.OFF] == frames[CueMode.FADE] == frames[CueMode.RING]
