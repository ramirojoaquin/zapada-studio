"""An alternative place of a note is lit only while its main note is lit: the string viewers (guitar, bass, ukulele)
and the bandoneon derive the alternatives from the lit notes of the very same instant, over many synthetic note
sequences (overlaps, chords, repeated notes, fast passages, notes at the limits of the range and wide jumps)."""
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.strings.string_layout import BASS_KIND, GUITAR_KIND, UKULELE_KIND
from zapada.app.viewers.strings.string_viewer import OffscreenStringViewer, StringScene
from zapada.app.viewers.winds import fingering_lines as lines
from zapada.app.viewers.winds.fingering_diagrams import PanelContext, bandoneon_lit, paint_panel, panel_rects
from zapada.app.viewers.winds.fingering_lines import BandoneonStep, ButtonAccordionStep
from zapada.app.viewers.winds.fingering_viewers import panel_state
from zapada.instruments.catalog import load_catalog
from zapada.instruments.string_notes import build_fretted_notes, build_strums
from zapada.instruments.tablature import instrument_neck

CATALOG = load_catalog()
STRING_INSTRUMENTS = ((GUITAR_KIND, "guitar"), (BASS_KIND, "bass-4-string"), (UKULELE_KIND, "ukulele"))


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def random_sequence(seed: int, low: int, high: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Notes of every shape: single notes, chords, overlaps, repeated pitches, very short and long ones, and wide
    jumps between the lowest and the highest pitch."""
    random = np.random.default_rng(seed)
    starts, ends, pitches = [], [], []
    now = 0.0
    for _ in range(60):
        now += float(random.choice([0.0, 0.02, 0.08, 0.25, 0.5, 1.5]))
        for pitch in random.choice([low, high, int(random.integers(low, high + 1))], size=int(random.integers(1, 4))):
            starts.append(now)
            ends.append(now + float(random.choice([0.03, 0.2, 0.7, 3.0])))
            pitches.append(int(pitch))
    return np.array(starts), np.array(ends), np.array(pitches)


@pytest.mark.parametrize("kind, instrument_id", STRING_INSTRUMENTS)
@pytest.mark.parametrize("seed", range(12))
def test_a_string_alternative_is_lit_only_with_its_main_note(kind, instrument_id, seed):
    instrument = CATALOG.get(instrument_id)
    neck = instrument_neck(instrument)
    starts, ends, pitches = random_sequence(seed, instrument.range_low, instrument.range_high)
    notes = build_fretted_notes(starts, ends, pitches, instrument, 0, neck)
    viewer = OffscreenStringViewer(kind)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, not instrument.frets,
                                        strums=build_strums(notes, "suggested")))
    seen_alternatives = 0
    # Forward steps, then a backward seek and a different step (a seek or a speed change only changes the instants).
    instants = [*np.arange(0.0, float(notes.ends.max()) + 1, 0.037), *np.arange(30.0, 0.0, -0.61)]
    for now in instants:
        state = viewer.lit_state(float(now))
        board = state.board
        lit = {int(index) for index in state.sounding}
        for place in state.alternatives:
            seen_alternatives += 1
            assert place.main in lit
            assert viewer.is_main_visible(board.first_fret, board.count, place.main)
            assert board.first_fret < place.fret <= board.first_fret + board.count
            assert place.string != int(notes.strings[place.main])
            assert int(viewer.scene.tuning[place.string]) + place.fret == int(notes.pitches[place.main])
    assert seen_alternatives > 0


def test_the_next_note_never_pushes_a_sounding_note_off_the_neck():
    instrument = CATALOG.get("guitar")
    neck = instrument_neck(instrument)
    # A note on a low fret sounds while a very high one comes next.
    starts, ends = np.array([0.0, 1.0]), np.array([1.5, 2.0])
    notes = build_fretted_notes(starts, ends, np.array([48, 88]), instrument, 0, neck)
    viewer = OffscreenStringViewer(GUITAR_KIND)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, False))
    state = viewer.lit_state(0.5)
    assert all(viewer.is_main_visible(state.board.first_fret, state.board.count, int(index))
               for index in state.sounding)


def melody(seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    starts, ends, pitches = random_sequence(seed, 55, 85)
    order = np.argsort(starts, kind="stable")
    return starts[order], ends[order], pitches[order]


@pytest.mark.parametrize("seed", range(8))
def test_a_bandoneon_alternative_belongs_to_a_lit_note_with_its_own_direction(seed):
    instrument = lines.viewer_instruments(lines.BANDONEON_VIEWER)[0]
    starts, ends, pitches = melody(seed)
    line = lines.build_bandoneon_line(starts, ends, pitches, instrument)
    seen_alternatives = 0
    for now in np.arange(0.0, float(line.ends.max()) + 1, 0.041):
        step, _ = panel_state(lines.BANDONEON_VIEWER, line, float(now))
        lit_places = bandoneon_lit(step)
        if step is None:
            assert not lit_places.lit and not lit_places.same and not lit_places.other
            continue
        for places, kind in ((lit_places.same, "same"), (lit_places.other, "other")):
            for place, direction in places.items():
                seen_alternatives += 1
                assert place not in lit_places.lit
                owners = [note for note in step.notes if note.choice.chosen.direction == direction and any(
                    (candidate.hand, candidate.number) == place
                    for candidate in getattr(note.choice, kind + "_direction"))]
                assert owners
    assert seen_alternatives > 0


def painted_diagram(context: PanelContext, step, is_next: bool) -> QImage:
    image = QImage(900, 420, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    paint_panel(painter, QRectF(0, 0, 900, 420), context, step, is_next)
    painter.end()
    return image.copy(panel_rects(QRectF(0, 0, 900, 420))[1].toRect())


def test_the_next_step_of_the_bandoneon_paints_no_alternatives_and_the_sounding_one_does():
    instrument = CATALOG.get("bandoneon")
    starts = np.array([1.0, 1.0])
    line = lines.build_bandoneon_line(starts, starts + 1.0, np.array([62, 71]), instrument)
    step = line.steps[0]
    assert any(note.choice.same_direction or note.choice.other_direction for note in step.notes)
    stripped = BandoneonStep(tuple(replace(note, choice=replace(note.choice, same_direction=(), other_direction=()))
                                   for note in step.notes), step.direction)
    context = PanelContext(lines.BANDONEON_VIEWER, instrument, lines.PITCH_WRITTEN, "C", theme.ACCENT.rgba())
    assert painted_diagram(context, step, True) == painted_diagram(context, stripped, True)
    assert painted_diagram(context, step, False) != painted_diagram(context, stripped, False)


def test_the_next_step_of_the_button_accordion_paints_no_alternatives_and_the_sounding_one_does():
    instrument = CATALOG.get("button-accordion")
    starts = np.array([1.0])
    line = lines.build_button_accordion_line(starts, starts + 1.0, np.array([50]), instrument, "C", 5)
    step = line.steps[0]
    assert step.notes[0].alternatives
    stripped = ButtonAccordionStep(tuple(replace(note, alternatives=()) for note in step.notes))
    context = PanelContext(lines.BUTTON_ACCORDION_VIEWER, instrument, lines.PITCH_WRITTEN, "C", theme.ACCENT.rgba(),
                           "C", 5)
    assert painted_diagram(context, step, True) == painted_diagram(context, stripped, True)
    assert painted_diagram(context, step, False) != painted_diagram(context, stripped, False)


def test_a_wide_chord_is_drawn_at_its_frets_and_never_as_a_false_open_string():
    instrument = CATALOG.get("guitar")
    neck = instrument_neck(instrument)
    # Fret 1 of the low E and fret 16 of the high E sound together, with no open string among them.
    notes = build_fretted_notes(np.array([0.0, 0.0]), np.array([2.0, 2.0]), np.array([41, 80]), instrument, 0, neck)
    viewer = OffscreenStringViewer(GUITAR_KIND)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, False))
    state = viewer.lit_state(1.0)
    frets = sorted(int(notes.frets[index]) for index in state.sounding)
    assert frets[0] >= 1 and frets[-1] - frets[0] >= 15
    assert all(viewer.is_main_visible(state.board.first_fret, state.board.count, int(index))
               for index in state.sounding)
    assert state.board.first_fret < frets[0]
    assert all(state.board.note_x(fret, False) > state.board.nut for fret in frets)


def test_the_next_note_is_never_drawn_off_the_neck():
    instrument = CATALOG.get("guitar")
    neck = instrument_neck(instrument)
    notes = build_fretted_notes(np.array([0.0, 1.0]), np.array([1.5, 2.0]), np.array([48, 88]), instrument, 0, neck)
    viewer = OffscreenStringViewer(GUITAR_KIND)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, False))
    state = viewer.lit_state(0.5)
    assert all(viewer.is_main_visible(state.board.first_fret, state.board.count, index) for index in state.upcoming)
