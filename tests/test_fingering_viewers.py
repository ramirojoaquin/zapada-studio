"""Scenes of the fingering viewers: an off-screen frame with a given time and known notes,
deterministic, and what is marked in each diagram (keys, valves, slide position, hole, button and bellows)."""
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.compact_bar import settle_layouts
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.time_lane import ChipLane, LaneNotes, LaneRow
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.app.viewers.winds.fingering_diagrams import (
    OPENING_COLOR,
    PanelContext,
    bandoneon_geometry,
    harmonica_geometry,
    info_lines,
    panel_rects,
    slide_geometry,
    top_notes_text,
    valve_geometry,
    woodwind_geometry,
)
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    HARMONICA_VIEWER,
    OPTION_INSTRUMENT,
    OPTION_KEY,
    PITCH_CONCERT,
    PITCH_WRITTEN,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    build_bandoneon_line,
    build_brass_line,
    build_harmonica_line,
    build_woodwind_line,
)
from zapada.app.viewers.winds.fingering_viewers import FingeringRow, FingeringViewers, OffscreenFingering
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note

WIDTH, HEIGHT = 1280, 330
CATALOG = load_catalog()


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def melody(*names: str, first: float = 1.0, step: float = 0.5):
    starts = first + np.arange(len(names)) * step
    return starts, starts + step * 0.9, np.array([parse_note(name) for name in names])


def scene_for(viewer: str, instrument_id: str, line, pitch_mode: str = PITCH_WRITTEN, key_name: str = "C"):
    scene = OffscreenFingering(viewer)
    scene.set_line(line, PanelContext(viewer, CATALOG.get(instrument_id), pitch_mode, key_name, theme.ACCENT.rgba()))
    return scene


def diagram_rect(scene: OffscreenFingering) -> QRectF:
    """The rectangle of the diagram in the panel that the scene already drew (the panel stays above the lane, and the
    height
    of the lane is decided by the scene according to its type)."""
    return panel_rects(scene.row_rects()[0][0])[1]


def is_tinted(color: QColor, target: QColor) -> bool:
    """The hue of the sought color, with at least 2/3 of its saturation: the lightened border of a lit button counts
    and the turned-off, gray buttons do not."""
    return abs(color.hue() - target.hue()) < 12 and color.saturation() > target.saturation() * 2 / 3


def pixel(image: QImage, point: QPointF) -> QColor:
    return image.pixelColor(round(point.x()), round(point.y()))


def test_the_frame_depends_only_on_time_and_does_not_move_the_clock():
    clock = PlaybackClock()
    clock.jump(9.0)
    line = build_woodwind_line(*melody("C#4", "E4", "G4"), CATALOG.get("alto-sax"))
    frame = QuadFrame(scene_for(WOODWIND_VIEWER, "alto-sax", line))
    first = render_frame(frame, WIDTH, HEIGHT, 1.2)
    assert render_frame(frame, WIDTH, HEIGHT, 1.2) == first
    assert render_frame(QuadFrame(scene_for(WOODWIND_VIEWER, "alto-sax", line)), WIDTH, HEIGHT, 1.2) == first
    assert render_frame(frame, WIDTH, HEIGHT, 1.7) != first
    assert clock.now() == 9.0


def test_the_alto_sax_marks_the_keys_of_the_fingering():
    """Real C#4 on the alto sax is written Bb4: first finger and bis pressed, the rest not."""
    instrument = CATALOG.get("alto-sax")
    line = build_woodwind_line(*melody("C#4"), instrument)
    pressed = line.steps[0].fingering.keys
    assert pressed == {"lh1", "bis"}
    scene = scene_for(WOODWIND_VIEWER, "alto-sax", line)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.2)
    _, places = woodwind_geometry(diagram_rect(scene), instrument.fingering_table)
    for key_id, (center, _) in places.items():
        assert is_tinted(pixel(image, center), theme.ACCENT) == (key_id in pressed), key_id
    lines = info_lines(scene.context, line.steps[0], False)
    assert lines.note == "Bb4" and lines.other_pitch == "Concert C#4"
    concert = info_lines(PanelContext(WOODWIND_VIEWER, instrument, PITCH_CONCERT, "C", 0), line.steps[0], False)
    assert concert.note == "C#4" and concert.other_pitch == "Written Bb4"


def test_what_the_table_does_not_cover_invents_no_keys():
    """The oboe D6 is outside the table: no key marked and the notice in red."""
    instrument = CATALOG.get("oboe")
    line = build_woodwind_line(*melody("D6"), instrument)
    assert line.steps[0].fingering is None and line.uncovered == 1
    scene = scene_for(WOODWIND_VIEWER, "oboe", line)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.2)
    _, places = woodwind_geometry(diagram_rect(scene), instrument.fingering_table)
    assert not any(is_tinted(pixel(image, center), theme.ACCENT) for center, _ in places.values())
    warnings = info_lines(scene.context, line.steps[0], False).warnings
    assert warnings[0][0] == "Not in the fingering table: no fingering shown"


def test_a_doubtful_note_says_so():
    line = build_woodwind_line(*melody("C7"), CATALOG.get("flute"))
    assert line.steps[0].fingering.is_doubtful
    warnings = info_lines(scene_for(WOODWIND_VIEWER, "flute", line).context, line.steps[0], False).warnings
    assert warnings[0][0].startswith("In doubt: ")


def test_the_trumpet_presses_valves_1_and_3():
    """Real C4 on the Bb trumpet is written D4: valves 1 and 3 down, 2 up."""
    instrument = CATALOG.get("trumpet-bb")
    line = build_brass_line(*melody("C4"), instrument)
    assert line.steps[0].fingering.valves == (1, 3)
    scene = scene_for(VALVES_VIEWER, "trumpet-bb", line)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.2)
    geometry = valve_geometry(diagram_rect(scene), instrument)
    for valve, center in geometry.centers.items():
        is_down = valve in (1, 3)
        cap = QPointF(center.x() - geometry.radius * 0.6, center.y() + (geometry.press_offset if is_down else 0))
        assert is_tinted(pixel(image, cap), theme.ACCENT) == is_down, valve


def test_the_trombone_marks_the_slide_position():
    instrument = CATALOG.get("trombone-tenor")
    line = build_brass_line(*melody("A2"), instrument)
    assert line.steps[0].fingering.slide_position == 2
    scene = scene_for(SLIDE_VIEWER, "trombone-tenor", line)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.2)
    geometry = slide_geometry(diagram_rect(scene), instrument)
    for position, center in geometry.marks.items():
        inside = QPointF(center.x() - geometry.radius * 0.6, center.y())
        assert is_tinted(pixel(image, inside), theme.ACCENT) == (position == 2), position


def test_the_harmonica_marks_the_hole_and_the_direction():
    """G4 on the diatonic in C is -2 (draw hole 2)."""
    instrument = CATALOG.get("diatonic-harmonica")
    line = build_harmonica_line(*melody("G4"), instrument, "C")
    option = line.steps[0].option
    assert (option.hole, option.blow) == (2, False)
    scene = scene_for(HARMONICA_VIEWER, "diatonic-harmonica", line)
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.2)
    geometry = harmonica_geometry(diagram_rect(scene), instrument.layout)
    for hole, rect in geometry.holes.items():
        corner = QPointF(rect.left() + 6, rect.top() + 6)
        assert is_tinted(pixel(image, corner), theme.ACCENT) == (hole == 2), hole
    assert info_lines(scene.context, line.steps[0], False).fingering == "-2  Draw"


def test_the_bandoneon_lights_the_chord_buttons_in_the_bellows_color():
    instrument = CATALOG.get("bandoneon")
    starts = np.array([1.0, 1.0, 1.0])
    pitches = np.array([parse_note(name) for name in ("C3", "E4", "G4")])
    line = build_bandoneon_line(starts, starts + 1.0, pitches, instrument)
    scene = scene_for(BANDONEON_VIEWER, "bandoneon", line)
    step, is_next = scene.panel_state(1.5)
    assert not is_next and len(step.notes) == 3
    lit = {(note.choice.chosen.hand, note.choice.chosen.number) for note in step.notes}
    color = OPENING_COLOR if step.direction == "open" else theme.VIOLET
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.5)
    geometry = bandoneon_geometry(diagram_rect(scene))
    for place, (center, radius) in geometry.buttons.items():
        top = QPointF(center.x(), center.y() - radius * 0.75)
        if place in lit:
            assert is_tinted(pixel(image, top), color), place
    others = [center for place, (center, _) in geometry.buttons.items() if place not in lit]
    assert sum(is_tinted(pixel(image, center), color) for center in others) <= 2 * len(step.notes)


def test_without_a_note_the_panel_previews_the_coming_one():
    line = build_brass_line(*melody("C4", first=2.0), CATALOG.get("trumpet-bb"))
    scene = scene_for(VALVES_VIEWER, "trumpet-bb", line)
    assert scene.panel_state(1.0) == (line.steps[0], True)
    assert scene.panel_state(0.0) == (None, False)
    assert scene.panel_state(2.2) == (line.steps[0], False)
    assert info_lines(scene.context, line.steps[0], True).caption == "Next: Trumpet in B flat"


def test_the_viewers_build_the_line_with_the_options_and_notify():
    viewers = FingeringViewers(PlaybackClock())
    notes = HandNoteIndex([{"pitch": parse_note(name), "start": index * 0.5, "end": index * 0.5 + 0.4,
                            "velocity": 90, "hand": "R"} for index, name in enumerate(("C#4", "E4", "G4", "D6"))])
    viewers.apply(WOODWIND_VIEWER, notes, "oboe", 0, theme.ACCENT)
    assert viewers.context(WOODWIND_VIEWER).instrument.id == "oboe"
    assert viewers.notice(WOODWIND_VIEWER) == "1 note without a fingering"
    viewers.set_option(WOODWIND_VIEWER, OPTION_INSTRUMENT, "tenor-sax")
    viewers.apply(WOODWIND_VIEWER, notes, "oboe", 0, theme.ACCENT)
    assert viewers.context(WOODWIND_VIEWER).instrument.id == "tenor-sax"
    assert viewers.options() == {WOODWIND_VIEWER: {OPTION_INSTRUMENT: "tenor-sax"}}
    viewers.apply(HARMONICA_VIEWER, notes, "oboe", 0, theme.ACCENT)
    assert "suggested (calculated, may have errors)" in viewers.notice(HARMONICA_VIEWER)
    viewers.set_option(HARMONICA_VIEWER, OPTION_KEY, "G")
    viewers.apply(HARMONICA_VIEWER, notes, "oboe", 0, theme.ACCENT)
    assert viewers.context(HARMONICA_VIEWER).key_name == "G"
    assert "suggested" not in viewers.notice(HARMONICA_VIEWER)
    viewers.set_option(HARMONICA_VIEWER, OPTION_KEY, "")
    assert viewers.options() == {WOODWIND_VIEWER: {OPTION_INSTRUMENT: "tenor-sax"}}


def test_a_section_in_lines_stacks_one_panel_and_one_lane_per_line():
    """Trumpet 1 (real C4, valves 1 and 3) on top and 2 (real A3, other valves) below:
    each row marks the valves of its own note."""
    instrument = CATALOG.get("trumpet-bb")
    top, bottom = build_brass_line(*melody("C4"), instrument), build_brass_line(*melody("A3"), instrument)
    context = PanelContext(VALVES_VIEWER, instrument, PITCH_WRITTEN, "C", theme.ACCENT.rgba())
    scene = scene_for(VALVES_VIEWER, "trumpet-bb", top)
    scene.set_rows((FingeringRow("Trompeta 1", top, context), FingeringRow("Trompeta 2", bottom, context)))
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 1.2)
    layout = scene.row_rects()
    assert len(layout) == 2 and layout[0][1].left() == layout[0][0].right() and layout[1][0].top() == HEIGHT / 2
    for line, (panel, _lane) in zip((top, bottom), layout, strict=True):
        diagram = panel_rects(QRectF(0, 0, round(panel.width()), round(panel.height())))[1]
        geometry = valve_geometry(diagram.translated(panel.left(), panel.top()), instrument)
        pressed = line.steps[0].fingering.valves
        for valve, center in geometry.centers.items():
            is_down = valve in pressed
            cap = QPointF(center.x() - geometry.radius * 0.6, center.y() + (geometry.press_offset if is_down else 0))
            assert is_tinted(pixel(image, cap), theme.ACCENT) == is_down, (line.steps[0].sounding, valve)
    assert top.steps[0].fingering.valves != bottom.steps[0].fingering.valves


class _ImageSink:
    """A renderer that only receives the images of the texts."""

    def set_image(self, key, image, version) -> None:
        pass


def test_the_chip_lane_does_not_paint_outside_its_rectangle():
    """With stacked lines, the panels are to the left of the lane: a long note that started before the edge
    leaves its tab and its trail inside the lane."""
    lane = ChipLane("valves")
    lane.set_notes(LaneNotes((LaneRow("Trompeta 1"), LaneRow("Trompeta 2")), np.array([0, 1], dtype=np.int32),
                             np.array([0.0, 9.5]), np.array([12.0, 10.5]), ("1-2", "0"),
                             (theme.ACCENT.rgba(), theme.ACCENT.rgba())))
    rect = QRectF(400.0, 0.0, 600.0, 120.0)
    batch = QuadBatch()
    lane.paint(batch, _ImageSink(), rect, 10.0, 6.0, 1.0)
    quads = np.concatenate(batch._chunks)
    assert len(quads) > 4
    assert quads[:, 0].min() >= rect.left() - 0.5
    assert (quads[:, 0] + quads[:, 2]).max() <= rect.right() + 0.5


def test_top_notes_text_shows_the_highest_three_and_how_many_more():
    notes = [SimpleNamespace(shown=pitch) for pitch in (60, 72, 64, 67, 55)]
    assert top_notes_text(notes) == "C5  G4  E4 +2"
    assert top_notes_text(notes[:2]) == "C5  C4"


def test_a_shown_fingering_viewer_survives_a_language_change(qapp):
    """Its rows are `row_rects`, not `layout`: QWidget.layout() keeps its meaning, so settling the layouts after a
    language change (as the app does) does not break on a shown fingering viewer."""
    viewers = FingeringViewers(PlaybackClock())
    holder = QWidget()
    layout = QVBoxLayout(holder)
    for canvas in viewers.canvases.values():
        layout.addWidget(canvas)
    holder.resize(800, 600)
    holder.show()
    assert all(canvas.layout() is None for canvas in viewers.canvases.values())
    settle_layouts(holder)
    holder.close()
