"""Acordeón de botones y tablatura de botones (VIS-23, VIS-27): la elección de botón de los sistemas C y B, la
numeración de la tablatura, el tamaño de los anillos según el tiempo, el carril de tiempo y los cuadros fuera de pantalla
del bandoneón y del acordeón (sin ventana: QT_QPA_PLATFORM=offscreen)."""
import itertools
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.time_lane import GUTTER_WIDTH, LaneNotes, LaneRow, TimeLane, bar_rect
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
from zapada.app.viewers.winds.approach_rings import (
    RING_LEAD_SECONDS,
    RING_START_SCALE,
    RingTargets,
    ring_opacity,
    ring_scale,
    upcoming_rings,
)
from zapada.app.viewers.winds.button_tablature import bandoneon_row, build_lane_notes, build_ring_targets
from zapada.app.viewers.winds.fingering_diagrams import PanelContext, accordion_geometry, button_places, panel_rects
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    OPTION_RINGS,
    OPTION_ROWS,
    OPTION_SYSTEM,
    RINGS_ON,
    build_bandoneon_line,
    build_button_accordion_line,
)
from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering, build_fingering
from zapada.instruments import button_accordion
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note

CATALOG = load_catalog()
WIDTH, HEIGHT = 1280, 420


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def melody(*names: str, first: float = 1.0, step: float = 0.5):
    starts = first + np.arange(len(names)) * step
    return starts, starts + step * 0.9, np.array([parse_note(name) for name in names], dtype=np.int32)


@pytest.mark.parametrize("system", button_accordion.SYSTEMS)
def test_con_3_filas_cada_nota_tiene_un_solo_boton_y_con_5_algunas_dos(system):
    three = button_accordion.load_buttons(system, 3)
    five = button_accordion.load_buttons(system, 5)
    assert len({button.midi for button in three}) == len(three)
    assert {button.midi for button in three} == set(range(button_accordion.LOWEST_MIDI,
                                                          button_accordion.HIGHEST_MIDI + 1))
    assert len(five) > len(three) and len({button.midi for button in five}) == len(three)


def test_las_filas_del_sistema_c_y_del_b_ponen_cada_nota_donde_la_dice_su_disposicion():
    """Do4 (60) en la fila 2 de los 2 sistemas; Do#4 sube a la fila 3 en el C y baja a la 1 en el B (el orden de las
    filas es el inverso)."""
    rows = {system: {midi: {button.row for button in button_accordion.buttons_for(system, 3, midi)}
                     for midi in (60, 61, 62)} for system in ("C", "B")}
    assert rows["C"] == {60: {2}, 61: {3}, 62: {1}}
    assert rows["B"] == {60: {2}, 61: {1}, 62: {3}}
    assert len(button_accordion.buttons_for("C", 5, 60)) == 2


def test_la_numeracion_va_de_1_en_el_boton_mas_grave_de_cada_fila():
    for system in button_accordion.SYSTEMS:
        for row in range(1, 6):
            buttons = [button for button in button_accordion.load_buttons(system, 5) if button.row == row]
            assert [button.number for button in buttons] == list(range(1, len(buttons) + 1))
            assert [button.midi for button in buttons] == sorted(button.midi for button in buttons)


def test_el_camino_de_menor_distancia_elige_botones_vecinos_en_una_escala():
    scale = [60, 62, 64, 65, 67, 69, 71, 72]
    for system in button_accordion.SYSTEMS:
        path = button_accordion.assign_buttons(scale, system, 5)
        assert [chosen.midi for chosen, _ in path] == scale
        steps = [button_accordion.hand_distance(first[0], second[0]) for first, second in itertools.pairwise(path)]
        assert max(steps) < 3.0
        assert all(chosen.midi == other.midi for chosen, others in path for other in others)
        assert any(others for _, others in path)
    assert tuple(button_accordion.assign_buttons([], "C", 5)) == ()


def test_el_camino_de_5_filas_no_se_aleja_mas_que_el_de_3():
    pitches = [60, 72, 61, 73, 60, 72]

    def total(row_count):
        path = button_accordion.assign_buttons(pitches, "C", row_count)
        return sum(button_accordion.hand_distance(first[0], second[0]) for first, second in itertools.pairwise(path))

    assert total(5) <= total(3)


def test_una_nota_fuera_del_rango_del_acordeon_lanza_error():
    with pytest.raises(ValueError):
        button_accordion.assign_buttons([20], "C", 5)


def test_el_anillo_mide_el_boton_en_el_ataque_y_crece_con_el_tiempo_que_falta():
    assert ring_scale(RING_LEAD_SECONDS) == pytest.approx(RING_START_SCALE)
    assert ring_scale(RING_LEAD_SECONDS / 2) == pytest.approx(1.0 + (RING_START_SCALE - 1.0) / 2)
    assert ring_scale(1e-6) == pytest.approx(1.0, abs=1e-5)
    assert ring_scale(0.0) is None and ring_scale(-0.2) is None and ring_scale(RING_LEAD_SECONDS + 0.01) is None
    sizes = [ring_scale(seconds) for seconds in (1.4, 1.0, 0.5, 0.1)]
    assert sizes == sorted(sizes, reverse=True)
    assert ring_opacity(RING_LEAD_SECONDS) < ring_opacity(0.5) < ring_opacity(0.0) == 1.0


def test_los_anillos_son_los_de_las_notas_que_atacan_dentro_del_adelanto_y_un_acorde_trae_varios():
    targets = RingTargets(np.array([1.0, 2.0, 2.0, 2.0, 5.0]), (("a", 1), ("a", 2), ("b", 3), ("b", 4), ("a", 5)),
                          (1, 2, 3, 4, 5))
    assert [ring[0] for ring in upcoming_rings(targets, 0.4)] == [("a", 1)]
    assert [ring[0] for ring in upcoming_rings(targets, 1.0)] == [("a", 2), ("b", 3), ("b", 4)]
    assert upcoming_rings(targets, 2.0) == []
    assert upcoming_rings(RingTargets(), 1.0) == []
    assert upcoming_rings(targets, 0.4)[0][2] == pytest.approx(0.6)


def test_la_tablatura_del_bandoneon_pone_la_mano_derecha_arriba_y_el_fuelle_en_el_renglon():
    line = build_bandoneon_line(*melody("C4", "D4", "E4", "C3"), CATALOG.get("bandoneon"))
    context = PanelContext(BANDONEON_VIEWER, CATALOG.get("bandoneon"), "written", "C", theme.ACCENT.rgba())
    lane = build_lane_notes(BANDONEON_VIEWER, line, context)
    assert len(lane.rows) == 4 and [row.group for row in lane.rows] == [0, 0, 1, 1]
    notes = [note for step in line.steps for note in step.notes]
    assert len(lane.labels) == len(notes) == len(lane.row_indexes)
    for note, label, row in zip(notes, lane.labels, lane.row_indexes, strict=True):
        chosen = note.choice.chosen
        assert label == str(chosen.number) and row == bandoneon_row(note)
        assert (row < 2) == (chosen.hand == "right")
    assert lane.starts.tolist() == line.note_starts.tolist()


def test_la_tablatura_del_acordeon_tiene_un_renglon_por_fila_y_el_numero_del_boton():
    instrument = CATALOG.get("button-accordion")
    line = build_button_accordion_line(*melody("C4", "C#4", "D4"), instrument, "C", 3)
    context = PanelContext(BUTTON_ACCORDION_VIEWER, instrument, "written", "C", theme.ACCENT.rgba(), "C", 3)
    lane = build_lane_notes(BUTTON_ACCORDION_VIEWER, line, context)
    assert len(lane.rows) == 3 and lane.row_indexes.tolist() == [step.notes[0].button.row - 1 for step in line.steps]
    assert list(lane.labels) == [str(step.notes[0].button.number) for step in line.steps]
    targets = build_ring_targets(BUTTON_ACCORDION_VIEWER, line, context)
    assert targets.places == tuple((step.notes[0].button.row, step.notes[0].button.number) for step in line.steps)
    with pytest.raises(ValueError):
        build_lane_notes("woodwind", line, context)


def test_el_carril_traduce_la_x_en_tiempo_y_la_barra_no_es_mas_angosta_que_su_rotulo():
    lane = TimeLane("test")
    rect = QRectF(0, 100, 800, 90)
    now, window = 10.0, 6.0
    left = rect.left() + GUTTER_WIDTH
    assert lane.time_at_x(left, rect, now, window) < now < lane.time_at_x(rect.right(), rect, now, window)
    assert lane.time_at_x(rect.right(), rect, now, window) - lane.time_at_x(left, rect, now, window) == \
        pytest.approx(window)
    _, _, width, _ = bar_rect(0, 20, 10, 12, 18)
    assert width >= 18
    lane.set_notes(LaneNotes((LaneRow("a"), LaneRow("b"))))
    assert lane.preferred_height(400) == pytest.approx(2 * 20 + 8)


def test_las_opciones_arman_el_sistema_las_filas_y_los_anillos():
    starts, ends, pitches = melody("C4", "E4")
    index = SimpleNamespace(starts=starts, ends=ends, pitches=pitches)
    options = {OPTION_SYSTEM: "B", OPTION_ROWS: "3", OPTION_RINGS: RINGS_ON}
    built = build_fingering(BUTTON_ACCORDION_VIEWER, index, "piano", options, 0, theme.ACCENT)
    assert (built.context.system, built.context.row_count, built.show_rings) == ("B", 3, True)
    default = build_fingering(BUTTON_ACCORDION_VIEWER, index, "piano", {}, 0, theme.ACCENT)
    assert (default.context.system, default.context.row_count, default.show_rings) == ("C", 5, False)
    assert not build_fingering("bandoneon", index, "piano", {}, 0, theme.ACCENT).show_rings
    assert build_fingering("bandoneon", index, "piano", options, 0, theme.ACCENT).show_rings


def scene(viewer: str, instrument_id: str, show_rings: bool, system: str = "C", rows: int = 5) -> OffscreenFingering:
    instrument = CATALOG.get(instrument_id)
    names = ("C4", "E4", "G4", "A4", "C5", "G4")
    if viewer == BANDONEON_VIEWER:
        line = build_bandoneon_line(*melody(*names), instrument)
        context = PanelContext(viewer, instrument, "written", "C", theme.ACCENT.rgba())
    else:
        line = build_button_accordion_line(*melody(*names), instrument, system, rows)
        context = PanelContext(viewer, instrument, "written", "C", theme.ACCENT.rgba(), system, rows)
    result = OffscreenFingering(viewer)
    result.set_line(line, context, show_rings)
    return result


@pytest.mark.parametrize("viewer, instrument_id", [(BANDONEON_VIEWER, "bandoneon"),
                                                   (BUTTON_ACCORDION_VIEWER, "button-accordion")])
def test_los_anillos_cambian_el_cuadro_solo_cuando_estan_encendidos_y_el_carril_dibuja(viewer, instrument_id):
    off = render_frame(QuadFrame(scene(viewer, instrument_id, False)), WIDTH, HEIGHT, 1.6)
    on = render_frame(QuadFrame(scene(viewer, instrument_id, True)), WIDTH, HEIGHT, 1.6)
    assert on != off
    assert render_frame(QuadFrame(scene(viewer, instrument_id, True)), WIDTH, HEIGHT, 1.6) == on
    assert render_frame(QuadFrame(scene(viewer, instrument_id, False)), WIDTH, HEIGHT, 0.2) != off


def test_el_acordeon_de_botones_cambia_el_dibujo_con_el_sistema_y_las_filas():
    frames = {(system, rows): render_frame(QuadFrame(scene(BUTTON_ACCORDION_VIEWER, "button-accordion", False,
                                                           system, rows)), WIDTH, HEIGHT, 1.6)
              for system in ("C", "B") for rows in (3, 5)}
    images = list(frames.values())
    assert all(first != second for position, first in enumerate(images) for second in images[position + 1:])


def test_los_botones_estan_dentro_del_panel_y_el_acordeon_de_5_filas_los_cabe_todos():
    panel = QRectF(0, 0, WIDTH, 300)
    diagram = panel_rects(panel)[1]
    instrument = CATALOG.get("button-accordion")
    for rows in (3, 5):
        context = PanelContext(BUTTON_ACCORDION_VIEWER, instrument, "written", "C", theme.ACCENT.rgba(), "C", rows)
        places = button_places(context, panel)
        assert len(places) == len(button_accordion.load_buttons("C", rows))
        for center, radius in places.values():
            assert diagram.contains(center) and radius > 4
    assert accordion_geometry(diagram, "B", 5).background.width() > 0
    assert button_places(context, QRectF(0, 0, 30, 20)) == {}
