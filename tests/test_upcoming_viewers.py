"""Upcoming on every viewer that draws an instrument: before its window a coming note leaves no trace on the drawing
(no dot, no finger, no dimmed note), with "No cue" it never shows, and in Ring mode only the ring closing onto its
spot shows, with the spot itself untouched until the note sounds. The notation views (lanes, rolls) are left out of
the comparison: they show what comes by design."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.approach_cues import DEFAULT_CUE_SECONDS, UPCOMING, CueMode
from zapada.app.viewers.drums.drum_viewer import OffscreenDrums, build_drum_hits
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.percussion.percussion_viewer import SET_MODE, OffscreenPercussion, build_percussion_hits
from zapada.app.viewers.piano.keyboard import OffscreenKeyboard, visual_palette
from zapada.app.viewers.strings.string_layout import BASS_KIND, BOWED_KIND, GUITAR_KIND, LEGEND_HEIGHT, UKULELE_KIND
from zapada.app.viewers.strings.string_viewer import OffscreenStringViewer, StringScene
from zapada.app.viewers.viewer_catalog import find_instrument
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.app.viewers.voice.voice_viewer import LABEL_COLUMN_WIDTH, OffscreenVoice, build_voice_notes
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    HARMONICA_VIEWER,
    OPTION_INSTRUMENT,
    OPTION_KEY,
    PIANO_ACCORDION_VIEWER,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    FingeringLine,
)
from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering, build_fingering
from zapada.instruments.catalog import load_catalog
from zapada.instruments.string_notes import build_bowed_notes, build_fretted_notes
from zapada.instruments.tablature import instrument_neck
from zapada.transcription.glides import GlidePaths

CATALOG = load_catalog()
# The note that sounds first (from 0 s to 2.4 s) and the coming one (from ONSET to ONSET + 1 s): a gap between them,
# so at ONSET - 0.3 s nothing sounds and only the cue may show.
FIRST_END = 2.4
ONSET = 3.0
TIMES = (ONSET - 1.0, ONSET - 0.3, ONSET, ONSET + 0.1)


@dataclass(frozen=True)
class ViewerCase:
    """A viewer with a synthetic part: `build(with_coming)` gives its scene with the coming note or without any note
    after the first one; `drawing(scene)` is the rectangle of the instrument drawing in the frame."""

    name: str
    width: int
    height: int
    build: Callable[[bool], object]
    drawing: Callable[[object], QRect]
    # Where the cue closes, when it is not on the drawing itself (the voice: at the playhead, over the grid).
    cue_area: Callable[[object], QRect] | None = None


def two_notes(first: int, coming: int, with_coming: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    starts, ends, pitches = [0.0], [FIRST_END], [first]
    if with_coming:
        starts.append(ONSET)
        ends.append(ONSET + 1.0)
        pitches.append(coming)
    return np.array(starts), np.array(ends), np.array(pitches, dtype=np.int32)


def whole(scene) -> QRect:
    return QRect(0, 0, scene.width(), scene.height())


def keyboard_scene(with_coming: bool) -> OffscreenKeyboard:
    starts, ends, pitches = two_notes(60, 64, with_coming)
    scene = OffscreenKeyboard()
    scene.set_palette(visual_palette())
    scene.set_notes(HandNoteIndex([{"pitch": int(pitch), "start": float(start), "end": float(end), "velocity": 96,
                                    "hand": "R"} for start, end, pitch in zip(starts, ends, pitches, strict=True)]))
    return scene


def drum_scene(with_coming: bool) -> OffscreenDrums:
    # A snare hit, then the kick.
    starts, _, pitches = two_notes(38, 36, with_coming)
    scene = OffscreenDrums()
    scene.set_hits(build_drum_hits(starts, pitches, np.full(len(starts), 100)))
    scene.set_note_color(QColor(theme.ACCENT))
    return scene


def drum_kit(scene: OffscreenDrums) -> QRect:
    return QRect(0, 0, int(scene.kit_width()), scene.height())


def percussion_scene(with_coming: bool) -> OffscreenPercussion:
    # Two instruments of the set struck together, then the second one again: the set is the same with and without
    # the coming hit.
    starts, pitches = [0.0, 0.0], [110, 111]
    if with_coming:
        starts.append(ONSET)
        pitches.append(111)
    scene = OffscreenPercussion()
    scene.set_hits(build_percussion_hits(np.array(starts), np.array(pitches), np.full(len(starts), 100),
                                         mode=SET_MODE))
    scene.set_note_color(QColor(theme.ACCENT))
    return scene


def percussion_set(scene: OffscreenPercussion) -> QRect:
    return QRect(0, 0, int(scene.set_panel_width()), scene.height())


def first_attack(notes):
    """The notes of the first attack only: the same placement (string, fret, finger) the whole part gave them."""
    count = int(notes.event_first[1])
    cut = {name: value[:count] for name, value in vars(notes).items()
           if isinstance(value, np.ndarray) and len(value) == len(notes) and not name.startswith("event_")}
    return dataclasses.replace(notes, **cut, event_starts=notes.event_starts[:1], event_first=notes.event_first[:2])


def string_scene(kind: str, instrument_id: str, first: int, coming: int) -> Callable[[bool], OffscreenStringViewer]:
    def build(with_coming: bool) -> OffscreenStringViewer:
        instrument = CATALOG.get(instrument_id)
        starts, ends, pitches = two_notes(first, coming, True)
        if kind == BOWED_KIND:
            notes = build_bowed_notes(starts, ends, pitches, instrument, 0)
            scene_notes = StringScene(notes if with_coming else first_attack(notes), instrument.strings, 0, 0, True)
        else:
            neck = instrument_neck(instrument)
            notes = build_fretted_notes(starts, ends, pitches, instrument, 0, neck)
            scene_notes = StringScene(notes if with_coming else first_attack(notes), neck.tuning, 0, neck.frets,
                                      not instrument.frets)
        scene = OffscreenStringViewer(kind)
        scene.set_string_scene(scene_notes)
        return scene
    return build


def string_neck(scene: OffscreenStringViewer) -> QRect:
    """The neck with its fret numbers: between the legend on top and the lane below, left of the panel."""
    lane = scene.lane_rect()
    bottom = int(lane.top()) if lane is not None else scene.height()
    return QRect(0, LEGEND_HEIGHT, int(scene.width() - scene.panel_width()), bottom - LEGEND_HEIGHT)


def first_step(line: FingeringLine) -> FingeringLine:
    """The line cut to its first step, as the whole part fingered it (the bandoneon picks the bellows direction of a
    note looking at the next one)."""
    kept = line.note_steps == 0
    return dataclasses.replace(line, starts=line.starts[:1], ends=line.ends[:1], steps=line.steps[:1],
                               note_starts=line.note_starts[kept], note_ends=line.note_ends[kept],
                               note_steps=line.note_steps[kept])


def wind_scene(viewer: str, instrument_id: str, first: int, coming: int) -> Callable[[bool], OffscreenFingering]:
    def build(with_coming: bool) -> OffscreenFingering:
        starts, ends, pitches = two_notes(first, coming, True)
        index = SimpleNamespace(starts=starts, ends=ends, pitches=pitches, hands=np.zeros(len(starts), dtype=np.int8),
                                glides=GlidePaths())
        built = build_fingering(viewer, index, instrument_id, {OPTION_INSTRUMENT: instrument_id, OPTION_KEY: "C"}, 0,
                                QColor(theme.ACCENT))
        scene = OffscreenFingering(viewer)
        scene.set_line(built.line if with_coming else first_step(built.line), built.context)
        return scene
    return build


def wind_panel(scene: OffscreenFingering) -> QRect:
    return scene.row_rects()[0][0].toRect()


def voice_scene(with_coming: bool) -> OffscreenVoice:
    starts, ends, pitches = two_notes(60, 64, with_coming)
    scene = OffscreenVoice()
    scene.set_voice(build_voice_notes(starts, ends, pitches, find_instrument("tenor")), None)
    scene.set_note_color(QColor(theme.ACCENT))
    return scene


def voice_pitch_row(scene: OffscreenVoice) -> QRect:
    """The pitch row: the keyboard column of the grid."""
    return QRect(0, 0, LABEL_COLUMN_WIDTH, scene.height())


def voice_playhead(scene: OffscreenVoice) -> QRect:
    """A band around the playhead, where the voice's ring closes onto the row of the coming note (the bar of that
    note is still further right at ONSET - 0.3 s)."""
    plot = scene.plot_rect()
    start, end = scene.visible_window()
    x = round(plot.left() + (scene.clock.now() - start) * plot.width() / (end - start))
    return QRect(x - 20, 0, 40, scene.height())


CASES = (
    ViewerCase("piano keyboard", 1000, 140, keyboard_scene, whole),
    ViewerCase("drum kit", 1000, 400, drum_scene, drum_kit),
    ViewerCase("percussion set", 1000, 400, percussion_scene, percussion_set),
    ViewerCase("guitar", 1440, 560, string_scene(GUITAR_KIND, "guitar", 50, 53), string_neck),
    ViewerCase("bass", 1440, 560, string_scene(BASS_KIND, "bass-4-string", 36, 38), string_neck),
    ViewerCase("ukulele", 1440, 560, string_scene(UKULELE_KIND, "ukulele", 60, 64), string_neck),
    ViewerCase("violin", 1440, 560, string_scene(BOWED_KIND, "violin", 71, 67), string_neck),
    ViewerCase("keys", 1280, 420, wind_scene(WOODWIND_VIEWER, "clarinet", 67, 69), wind_panel),
    ViewerCase("valves", 1280, 420, wind_scene(VALVES_VIEWER, "trumpet-bb", 67, 69), wind_panel),
    ViewerCase("slide", 1280, 420, wind_scene(SLIDE_VIEWER, "trombone-tenor", 60, 65), wind_panel),
    ViewerCase("harmonica", 1280, 420, wind_scene(HARMONICA_VIEWER, "diatonic-harmonica", 64, 67), wind_panel),
    ViewerCase("bandoneon", 1280, 420, wind_scene(BANDONEON_VIEWER, "bandoneon", 67, 69), wind_panel),
    ViewerCase("button accordion", 1280, 420, wind_scene(BUTTON_ACCORDION_VIEWER, "button-accordion", 67, 69),
               wind_panel),
    ViewerCase("piano accordion", 1280, 420, wind_scene(PIANO_ACCORDION_VIEWER, "piano-accordion", 67, 69),
               wind_panel),
    ViewerCase("voice", 1000, 400, voice_scene, voice_pitch_row, voice_playhead),
)
CASE_NAMES = [case.name for case in CASES]


def render_case(case: ViewerCase, with_coming: bool, mode: CueMode, seconds: float,
                area: Callable[[object], QRect] | None = None) -> tuple[QImage, QRect]:
    """The frame of the case at `seconds` with Upcoming in `mode`, and the rectangle of `area` (its instrument drawing
    unless given)."""
    previous = (UPCOMING.cue, UPCOMING.seconds)
    UPCOMING.cue, UPCOMING.seconds = mode, DEFAULT_CUE_SECONDS
    try:
        scene = case.build(with_coming)
        image = render_frame(QuadFrame(scene), case.width, case.height, seconds, 1.0)
        return image, (area or case.drawing)(scene)
    finally:
        UPCOMING.cue, UPCOMING.seconds = previous


def pixels(image: QImage, rect: QRect) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    rows = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return rows[rect.top():rect.bottom() + 1, rect.left():rect.right() + 1].copy()


def changed(case: ViewerCase, mode: CueMode, seconds: float, area: Callable[[object], QRect] | None = None
            ) -> np.ndarray:
    """The pixels of the area that the coming note changes: the frame with it against the frame without it."""
    image, rect = render_case(case, True, mode, seconds, area)
    reference, _ = render_case(case, False, mode, seconds, area)
    return np.any(pixels(image, rect) != pixels(reference, rect), axis=2)


@pytest.fixture(scope="module", autouse=True)
def application():
    application = QApplication.instance() or QApplication([])
    # The first frame of each viewer loads its fonts and may differ by a hair from the next ones.
    for case in CASES:
        render_case(case, False, CueMode.OFF, 0.0)
    return application


@pytest.mark.parametrize("mode", [CueMode.OFF, CueMode.FADE, CueMode.RING])
@pytest.mark.parametrize("name", CASE_NAMES)
def test_before_its_window_a_coming_note_leaves_no_trace_on_the_instrument(name, mode):
    case = CASES[CASE_NAMES.index(name)]
    assert not changed(case, mode, ONSET - 1.0).any()
    if case.cue_area is not None:
        assert not changed(case, mode, ONSET - 1.0, case.cue_area).any()


@pytest.mark.parametrize("name", CASE_NAMES)
def test_with_no_cue_a_coming_note_never_shows_on_the_instrument(name):
    case = CASES[CASE_NAMES.index(name)]
    assert not changed(case, CueMode.OFF, ONSET - 0.3).any()
    if case.cue_area is not None:
        assert not changed(case, CueMode.OFF, ONSET - 0.3, case.cue_area).any()


@pytest.mark.parametrize("name", CASE_NAMES)
def test_in_its_window_only_the_ring_closes_and_the_spot_keeps_no_mark(name, monkeypatch):
    case = CASES[CASE_NAMES.index(name)]
    area = case.cue_area or case.drawing
    ring = changed(case, CueMode.RING, ONSET - 0.3, area)
    assert ring.any()
    image, rect = render_case(case, True, CueMode.RING, ONSET - 0.3, area)
    accent = pixels(image, rect)[ring]
    # The ring is the accent color over the drawing: red above blue (ARGB32 is stored as B, G, R, A).
    assert (accent[:, 2].astype(int) > accent[:, 0].astype(int)).all()
    # Without the rings, the frame with the coming note is the frame without it: no dot, finger or dimmed note.
    monkeypatch.setattr(QuadBatch, "add_rings", lambda *_arguments, **_options: None)
    assert not changed(case, CueMode.RING, ONSET - 0.3, area).any()
    assert not changed(case, CueMode.RING, ONSET - 0.3).any()


@pytest.mark.parametrize("name", CASE_NAMES)
def test_the_coming_note_lights_its_spot_when_it_sounds(name):
    case = CASES[CASE_NAMES.index(name)]
    for mode in (CueMode.OFF, CueMode.RING):
        assert changed(case, mode, ONSET + 0.1, case.cue_area).any() or changed(case, mode, ONSET + 0.1).any()
