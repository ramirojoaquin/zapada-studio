"""Scenes of the string viewers off screen: a frame given a time, always the same, with the note
marked on its string and fret (guitar and bass), on its string and finger (violin) and the strum hit that sounds
(ukulele)."""
import dataclasses

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.strings.string_layout import BASS_KIND, BOWED_KIND, GUITAR_KIND, UKULELE_KIND
from zapada.app.viewers.strings.string_viewer import OffscreenStringViewer, StringScene
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note
from zapada.instruments.string_notes import build_bowed_notes, build_fretted_notes, build_harmony, build_strums
from zapada.instruments.tablature import instrument_neck

CATALOG = load_catalog()
WIDTH, HEIGHT = 1440, 560


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def is_accent(color: QColor) -> bool:
    return abs(color.hue() - theme.ACCENT.hue()) < 12 and color.saturation() > 120 and color.value() > 150


def fretted_viewer(kind: str, instrument_id: str, pitches: list[int], starts: list[float], duration: float = 0.9):
    instrument = CATALOG.get(instrument_id)
    neck = instrument_neck(instrument)
    starts_array = np.array(starts, dtype=float)
    notes = build_fretted_notes(starts_array, starts_array + duration, np.array(pitches), instrument, 0, neck)
    viewer = OffscreenStringViewer(kind)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, not instrument.frets,
                                        strums=build_strums(notes, "suggested")))
    return viewer


def render(viewer, seconds: float) -> QImage:
    return render_frame(QuadFrame(viewer), WIDTH, HEIGHT, seconds, 1.0)


def test_the_frame_depends_only_on_time():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45, 52, 57, 60, 64, 48], [0, 0, 0, 0, 0, 1.0])
    frame = QuadFrame(viewer)
    first = render_frame(frame, WIDTH, HEIGHT, 0.5, 1.0)
    assert render_frame(frame, WIDTH, HEIGHT, 0.5, 1.0) == first
    assert render_frame(frame, WIDTH, HEIGHT, 1.5, 1.0) != first


def test_the_guitar_marks_the_string_and_fret_of_what_sounds():
    # D3 on the A string, fret 5.
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("D3")], [0.5], duration=1.0)
    image = render(viewer, 1.0)
    notes = viewer.scene.notes
    string, fret = int(notes.strings[0]), int(notes.frets[0])
    board = viewer.board(0)
    x, y = board.note_x(fret, False), board.string_ys[string]
    # The center of the dot carries the written finger: the edge of the circle is checked.
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    # The string that sounds is painted toward the bridge; the note of the next fret has no dot of its own.
    assert is_accent(image.pixelColor(round(board.note_x(fret + 3, False)), round(y)))
    assert not is_accent(image.pixelColor(round(x) - 10, round(board.string_ys[(string + 2) % 6])))
    # Before it sounds, the place is free of full color (only what follows, dotted and faint).
    before = render(viewer, 0.0)
    assert not is_accent(before.pixelColor(round(x) - 6, round(y)))


def test_the_bass_says_string_fret_and_finger_and_the_function_in_the_chord():
    # C2 on the E string, fret 8, finger 4 (hand at the 5th): as in the bass viewer mockup.
    viewer = fretted_viewer(BASS_KIND, "bass-4-string", [parse_note("C2"), parse_note("D2")], [0.5, 1.5])
    notes = viewer.scene.notes
    # The harmony of the work is A minor (A3, C4, E4); with the C in the bass it reads C6 (the same as Am/C).
    viewer.scene.harmony = build_harmony(np.zeros(3), np.full(3, 4.0), np.array([57, 60, 64]), 0)
    assert (int(notes.strings[0]), int(notes.frets[0]), int(notes.fingers[0])) in ((0, 8, 4), (1, 3, 3))
    image = render(viewer, 1.0)
    board = viewer.board(0)
    x, y = board.note_x(int(notes.frets[0]), False), board.string_ys[int(notes.strings[0])]
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    chord = viewer._context_chord(1.0, notes.sounding(1.0))
    assert chord is not None and chord.symbol in ("C6", "Am/C")
    assert viewer._place_text(0).startswith("String ")


def test_the_violin_marks_the_string_and_the_finger():
    violin = CATALOG.get("violin")
    notes = build_bowed_notes(np.array([0.5]), np.array([1.5]), np.array([parse_note("B4")]), violin, 0)
    viewer = OffscreenStringViewer(BOWED_KIND)
    viewer.set_string_scene(StringScene(notes, violin.strings, 0, 0, True))
    assert (int(notes.strings[0]), int(notes.fingers[0]), int(notes.hand_positions[0])) == (2, 1, 1)
    image = render(viewer, 1.0)
    board = viewer.board(0)
    x, y = board.note_x(int(notes.frets[0]), True), board.string_ys[2]
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    assert viewer._place_text(0) == "String A, finger 1"


def test_the_violin_marks_the_double_stop_on_the_fingerboard_the_panel_and_the_lane():
    violin = CATALOG.get("violin")
    notes = build_bowed_notes(np.array([0.5, 0.5]), np.array([1.5, 1.5]),
                              np.array([parse_note("A4"), parse_note("F#4")]), violin, 0)
    viewer = OffscreenStringViewer(BOWED_KIND)
    viewer.set_string_scene(StringScene(notes, violin.strings, 0, 0, True))
    image = render(viewer, 1.0)
    board = viewer.board(0)
    # A4 open on the A string and F#4 with finger 2 on the D one: the 2 dots lit.
    x, y = board.note_x(int(notes.frets[1]), True), board.string_ys[1]
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    assert viewer._place_text(1) == "String D, finger 2"
    assert viewer._lane_row_offset(0) < 0 < viewer._lane_row_offset(1)
    single = build_bowed_notes(np.array([0.5]), np.array([1.5]), np.array([parse_note("A4")]), violin, 0)
    viewer.set_string_scene(StringScene(single, violin.strings, 0, 0, True))
    assert viewer._lane_row_offset(0) == 0.0


def test_the_ukulele_lights_the_sounding_strum():
    chord = [60, 64, 67, 69]
    slots = [0, 2, 3, 5, 6, 7]
    starts = [slot * 0.25 for slot in slots for _ in chord]
    viewer = fretted_viewer(UKULELE_KIND, "ukulele", chord * len(slots), starts, duration=0.2)
    strums = viewer.scene.strums
    assert len(strums) == 6
    moment = float(strums.times[2]) + 0.05
    image = render(viewer, moment)
    lane = viewer.lane_rect()
    start = moment - viewer.window_seconds * 0.22
    x = lane.left() + (float(strums.times[2]) - start) * lane.width() / viewer.window_seconds
    middle = lane.top() + 28 + (lane.height() - 28) / 2
    region = [image.pixelColor(round(x) + dx, round(middle) + dy) for dx in range(-8, 9) for dy in range(-14, 15)]
    assert any(is_accent(color) for color in region)


def test_compact_leaves_only_the_fingerboard():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45, 52, 57, 60, 64, 48], [0, 0, 0, 0, 0, 1.0])
    viewer.set_parts_shown(False, False)
    render(viewer, 0.5)
    assert viewer.lane_rect() is None and viewer.panel_width() == 0 and viewer.shows_compact()
    viewer.set_parts_shown(True, True)
    render(viewer, 0.5)
    assert viewer.lane_rect() is not None and viewer.panel_width() > 0


def test_the_chord_panel_and_the_lane_hide_one_at_a_time():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45, 52, 57, 60, 64, 48], [0, 0, 0, 0, 0, 1.0])
    viewer.set_parts_shown(False, True)
    render(viewer, 0.5)
    assert viewer.panel_width() == 0 and viewer.lane_rect() is not None and not viewer.shows_compact()
    viewer.set_parts_shown(True, False)
    render(viewer, 0.5)
    assert viewer.panel_width() > 0 and viewer.lane_rect() is None


def test_a_guitar_part_without_chords_gives_the_panel_width_to_the_fingerboard():
    instrument = CATALOG.get("guitar")
    neck = instrument_neck(instrument)
    melody = np.array([parse_note("E4"), parse_note("G4")])
    starts = np.array([0.0, 1.0])
    notes = build_fretted_notes(starts, starts + 0.9, melody, instrument, 0, neck)
    viewer = OffscreenStringViewer(GUITAR_KIND)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, False))
    render(viewer, 0.5)
    assert viewer.panel_width() == 0
    assert viewer.board(0).right > WIDTH - 100
    chords = fretted_viewer(GUITAR_KIND, "guitar", [45, 52, 57, 60, 64, 48], [0, 0, 0, 0, 0, 1.0])
    render(chords, 0.5)
    assert chords.panel_width() > 0


def test_the_fret_window_keeps_the_nut_if_there_is_an_open_string():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45], [0])
    neck_frets = viewer.scene.neck_frets
    assert viewer.fret_window([0, 3, 15], True) == (0, 15)
    # With an open string and a note above fret 15, the fretboard lengthens and keeps the nut.
    assert viewer.fret_window([0, 17], True) == (0, 18)
    # Without open strings the window goes up just enough to show the highest note.
    first, count = viewer.fret_window([12, 19], False)
    assert (first, count) == (neck_frets - 15, 15)
    assert viewer.fret_window([], False) == (0, 15)


def test_the_neck_always_shows_the_chips_with_the_open_string_names():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("C4")], [0.5], duration=1.0)
    viewer.set_note_color(QColor("#c8f06a"))
    image = render(viewer, 0.0)
    board = viewer.board(0)
    background = image.pixelColor(2, 2)
    for string in range(len(viewer.scene.tuning)):
        # The edge of the marker (10 px from its center) is distinguishable from the background and is not full color:
        # nothing sounds yet.
        chip = image.pixelColor(round(board.note_x(0, False)) - 10, round(board.string_ys[string]))
        assert chip != background
        assert not is_accent(chip)


def test_a_sounding_open_string_fills_its_chip_and_lights_the_string():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("D3"), parse_note("G3")], [0.5, 2.0], duration=1.0)
    notes = viewer.scene.notes
    assert [int(finger) for finger in notes.fingers] == [0, 0]
    string = int(notes.strings[0])
    sounding = render(viewer, 1.0)
    board = viewer.board(0)
    x, y = round(board.note_x(0, False)), round(board.string_ys[string])
    assert is_accent(sounding.pixelColor(x - 7, y)) and is_accent(sounding.pixelColor(x + 8, y))
    # Between the nut and the marker the string carries the full color while it sounds; afterwards it goes back to its
    # gray.
    assert is_accent(sounding.pixelColor(x + 12, y))
    silent = render(viewer, 1.5)
    assert not is_accent(silent.pixelColor(x - 7, y)) and not is_accent(silent.pixelColor(x + 12, y))


def test_the_sounding_string_is_painted_from_the_pressed_fret_to_the_bridge_and_the_other_side_stays():
    # Fretted C3 (fret 3 of the A string) and open G3 (G string) at the same time.
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("C3"), parse_note("G3")], [0.5, 0.5], duration=1.0)
    notes = viewer.scene.notes
    image = render(viewer, 0.8)
    board = viewer.board(0)
    for index in range(len(notes)):
        string, fret = int(notes.strings[index]), int(notes.frets[index])
        y = round(board.string_ys[string])
        start = viewer.vibration_start(board, index)
        expected = board.nut if fret == 0 else board.fret_line_x(fret)
        assert start == expected
        assert is_accent(image.pixelColor(round(start) + 14, y))
        assert is_accent(image.pixelColor(round(board.fret_line_x(board.count)) - 2, y))
        if fret:
            # On the other side of the finger the string stays gray.
            assert not is_accent(image.pixelColor(round(start) - 100, y))
    silent = [string for string in range(6) if string not in {int(value) for value in notes.strings}]
    assert not is_accent(image.pixelColor(round(board.nut) + 200, round(board.string_ys[silent[0]])))


def test_the_violin_paints_the_string_from_the_finger_to_the_bridge():
    violin = CATALOG.get("violin")
    notes = build_bowed_notes(np.array([0.5]), np.array([1.5]), np.array([parse_note("B4")]), violin, 0)
    viewer = OffscreenStringViewer(BOWED_KIND)
    viewer.set_string_scene(StringScene(notes, violin.strings, 0, 0, True))
    image = render(viewer, 1.0)
    board = viewer.board(0)
    y = round(board.string_ys[int(notes.strings[0])])
    finger = board.fret_line_x(int(notes.frets[0]))
    assert viewer.vibration_start(board, 0) == finger
    assert is_accent(image.pixelColor(round(finger) + 30, y))
    assert not is_accent(image.pixelColor(round(finger) - 30, y))


def test_the_string_strength_follows_the_velocity_and_decays_as_the_note_ends():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("D3"), parse_note("G3")], [0.0, 0.0], duration=2.0)
    notes = viewer.scene.notes
    soft, loud = (int(np.flatnonzero(notes.pitches == parse_note(name))[0]) for name in ("D3", "G3"))
    velocities = np.zeros(len(notes), dtype=np.int16)
    velocities[soft], velocities[loud] = 30, 120
    viewer.scene.notes = dataclasses.replace(notes, velocities=velocities)
    assert viewer.vibration_strength(loud, 1.0) > viewer.vibration_strength(soft, 1.0) > 0.4
    assert viewer.vibration_strength(loud, 1.0) == pytest.approx(0.4 + 0.6 * 120 / 127)
    assert viewer.vibration_strength(loud, 1.9) < viewer.vibration_strength(loud, 1.6)
    assert viewer.vibration_strength(loud, 2.0) == 0.0
    viewer.scene.notes = dataclasses.replace(notes, velocities=np.zeros(len(notes), dtype=np.int16))
    assert viewer.vibration_strength(loud, 1.0) == pytest.approx(0.4 + 0.6 * 80 / 127)


def test_the_velocity_travels_with_each_note_to_the_strings():
    guitar = CATALOG.get("guitar")
    neck = instrument_neck(guitar)
    pitches = np.array([parse_note("G3"), parse_note("D3"), parse_note("E4")])
    starts = np.array([0.0, 0.0, 1.0])
    velocities = np.array([100, 50, 70])
    notes = build_fretted_notes(starts, starts + 0.5, pitches, guitar, 0, neck, velocities)
    assert {int(p): int(v) for p, v in zip(notes.pitches, notes.velocities, strict=True)} == {55: 100, 50: 50, 64: 70}
    violin = CATALOG.get("violin")
    bowed = build_bowed_notes(starts[[0, 2]], starts[[0, 2]] + 0.5, np.array([parse_note("A4"), parse_note("B4")]),
                              violin, 0, 0, np.array([90, 40]))
    assert [int(v) for v in bowed.velocities] == [90, 40]
