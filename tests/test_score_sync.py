"""Sincronía de la partitura (COMP-15): interpolación entre anclas, armado desde pulsos con rubato, toques, arrastre,
historia y archivo."""
import math

import numpy as np
import pytest

from zapada.score.score_sync import (
    MIN_GAP_SECONDS,
    ORIGIN_AUTO,
    ORIGIN_MANUAL,
    ScoreSyncError,
    SyncAnchor,
    SyncTable,
    arm_from_downbeats,
    arm_from_grid,
    drag_seconds,
    measure_position,
    read_sync_file,
    sync_clock,
    write_sync_file,
)
from zapada.score.score_timing import QuarterClock, TempoGrid
from zapada.works.markers import read_downbeats

MEASURES = 64
QUARTERS_PER_MEASURE = 4
MEASURE_QUARTERS = [float(index * QUARTERS_PER_MEASURE) for index in range(MEASURES)]


def rubato_seconds(quarters: np.ndarray) -> np.ndarray:
    """Segundos de cada negra con un tempo que va y viene entre 60 y 140 por minuto (rubato fuerte y periódico)."""
    fine = np.linspace(0.0, MEASURES * QUARTERS_PER_MEASURE, MEASURES * QUARTERS_PER_MEASURE * 50 + 1)
    beats_per_minute = 100.0 + 40.0 * np.sin(2 * math.pi * fine / 90.0)
    step = 60.0 / beats_per_minute
    cumulative = np.concatenate([[0.0], np.cumsum((step[1:] + step[:-1]) / 2 * np.diff(fine))]) + 3.0
    return np.interp(quarters, fine, cumulative)


def worst_error_in_measures(clock: QuarterClock) -> float:
    """El peor error de posición del cursor, en compases, sobre 2000 instantes de la pieza."""
    starts = rubato_seconds(np.array(MEASURE_QUARTERS))
    worst = 0.0
    for seconds in np.linspace(starts[0], starts[-1], 2000):
        truth = float(np.interp(seconds, starts, np.arange(MEASURES)))
        worst = max(worst, abs(measure_position(clock, MEASURE_QUARTERS, float(seconds)) - truth))
    return worst


def test_el_reloj_por_anclas_interpola_entre_ellas_y_sigue_la_pendiente_fuera():
    anchors = [SyncAnchor(0, 10.0), SyncAnchor(2, 14.0), SyncAnchor(4, 22.0)]
    clock = sync_clock(anchors, [0.0, 4.0, 8.0, 12.0, 16.0])
    assert clock.seconds_at(4.0) == pytest.approx(12.0)
    assert clock.seconds_at(10.0) == pytest.approx(16.0)
    assert clock.seconds_at(18.0) == pytest.approx(24.0)
    assert clock.seconds_at(-2.0) == pytest.approx(9.0)
    assert measure_position(clock, [0.0, 4.0, 8.0, 12.0, 16.0], 18.0) == pytest.approx(3.0)


def test_con_menos_de_dos_anclas_validas_no_hay_reloj():
    assert sync_clock([], MEASURE_QUARTERS) is None
    assert sync_clock([SyncAnchor(3, 5.0)], MEASURE_QUARTERS) is None
    assert sync_clock([SyncAnchor(3, 5.0), SyncAnchor(900, 9.0)], MEASURE_QUARTERS) is None


def test_las_anclas_fuera_de_orden_se_ignoran_en_el_reloj():
    clock = sync_clock([SyncAnchor(0, 1.0), SyncAnchor(2, 9.0), SyncAnchor(3, 5.0), SyncAnchor(4, 11.0)],
                       MEASURE_QUARTERS)
    assert clock.seconds_at(MEASURE_QUARTERS[4]) == pytest.approx(11.0)
    assert clock.seconds_at(MEASURE_QUARTERS[3]) == pytest.approx(10.0)


def test_armar_desde_los_tiempos_fuertes_con_rubato_deja_el_cursor_a_menos_de_una_decima_de_compas():
    truth = rubato_seconds(np.array(MEASURE_QUARTERS))
    jitter = np.random.default_rng(7).uniform(-0.015, 0.015, MEASURES)
    anchors = arm_from_downbeats(MEASURES, list(truth + jitter))
    assert len(anchors) == MEASURES and {anchor.origin for anchor in anchors} == {ORIGIN_AUTO}
    armed_error = worst_error_in_measures(sync_clock(anchors, MEASURE_QUARTERS))
    constant = QuarterClock([0.0, MEASURE_QUARTERS[-1]], [float(truth[0]), float(truth[-1])])
    constant_error = worst_error_in_measures(constant)
    assert armed_error < 0.1
    assert constant_error > 1.0
    assert armed_error < constant_error / 10


def test_armar_desde_el_mapa_de_tempo_sigue_el_rubato_y_exige_los_mismos_compases():
    truth = rubato_seconds(np.array([*MEASURE_QUARTERS, MEASURES * QUARTERS_PER_MEASURE]))
    beats = tuple(float(value) for value in rubato_seconds(np.arange(0, MEASURES * QUARTERS_PER_MEASURE + 1.0)))
    grid = TempoGrid(beats, tuple((index * QUARTERS_PER_MEASURE, QUARTERS_PER_MEASURE) for index in range(MEASURES)))
    anchors = arm_from_grid(MEASURES, grid)
    assert [anchor.seconds for anchor in anchors] == pytest.approx(list(truth[:MEASURES]))
    assert worst_error_in_measures(sync_clock(anchors, MEASURE_QUARTERS)) < 0.02
    assert arm_from_grid(MEASURES + 1, grid) == ()


def test_con_pocos_toques_el_error_crece_entre_ellos_pero_sigue_acotado():
    truth = rubato_seconds(np.array(MEASURE_QUARTERS))
    every_eighth = [SyncAnchor(index, float(truth[index])) for index in range(0, MEASURES, 8)] + [
        SyncAnchor(MEASURES - 1, float(truth[-1]))]
    every_fourth = [SyncAnchor(index, float(truth[index])) for index in range(0, MEASURES, 4)] + [
        SyncAnchor(MEASURES - 1, float(truth[-1]))]
    sparse = worst_error_in_measures(sync_clock(every_eighth, MEASURE_QUARTERS))
    denser = worst_error_in_measures(sync_clock(every_fourth, MEASURE_QUARTERS))
    assert denser < sparse < 1.0


def test_los_tiempos_fuertes_pegados_o_de_mas_se_descartan_al_armar():
    anchors = arm_from_downbeats(3, [1.0, 1.01, 3.0, 5.0, 7.0])
    assert [(anchor.measure, anchor.seconds) for anchor in anchors] == [(0, 1.0), (2, 3.0)]


def test_un_toque_pone_el_ancla_y_saca_las_que_quedan_fuera_de_orden():
    table = SyncTable(10, [SyncAnchor(index, 2.0 * index, ORIGIN_AUTO) for index in range(10)])
    assert table.tap(5, 7.0)
    assert (5, 7.0) in [(anchor.measure, anchor.seconds) for anchor in table.anchors]
    assert all(anchor.seconds < 7.0 for anchor in table.anchors if anchor.measure < 5)
    assert all(anchor.seconds > 7.0 for anchor in table.anchors if anchor.measure > 5)
    assert table.anchor_at(5).origin == ORIGIN_MANUAL
    assert table.next_measure_to_tap() == 6


def test_los_toques_fuera_de_la_partitura_no_hacen_nada():
    table = SyncTable(4)
    assert not table.tap(4, 1.0) and not table.tap(-1, 1.0) and not table.tap(0, -1.0)
    assert table.anchors == ()


def test_arrastrar_no_cruza_a_las_vecinas():
    table = SyncTable(5, [SyncAnchor(0, 1.0), SyncAnchor(2, 5.0), SyncAnchor(4, 9.0)])
    assert table.move(2, 20.0)
    assert table.anchor_at(2).seconds == pytest.approx(9.0 - MIN_GAP_SECONDS)
    assert table.move(2, -3.0)
    assert table.anchor_at(2).seconds == pytest.approx(1.0 + MIN_GAP_SECONDS)
    assert not table.move(1, 3.0)


def test_el_segundo_del_arrastre_sale_del_ancho_y_la_duracion_del_compas():
    assert drag_seconds(10.0, 50.0, 100.0, 2.0, 0.0, 20.0) == pytest.approx(11.0)
    assert drag_seconds(10.0, -50.0, 100.0, 2.0, 0.0, 20.0) == pytest.approx(9.0)
    assert drag_seconds(10.0, 5000.0, 100.0, 2.0, 0.0, 12.0) == pytest.approx(12.0 - MIN_GAP_SECONDS)
    assert drag_seconds(10.0, 5.0, 0.0, 2.0, 0.0, 12.0) == pytest.approx(10.0)


def test_quitar_deshacer_y_rehacer_vuelven_a_cada_estado():
    table = SyncTable(6)
    table.tap(0, 1.0)
    table.tap(1, 3.0)
    table.tap(2, 5.0)
    assert table.remove(1)
    assert [anchor.measure for anchor in table.anchors] == [0, 2]
    assert table.undo() and [anchor.measure for anchor in table.anchors] == [0, 1, 2]
    assert table.undo() and [anchor.measure for anchor in table.anchors] == [0, 1]
    assert table.redo() and [anchor.measure for anchor in table.anchors] == [0, 1, 2]
    assert table.redo() and [anchor.measure for anchor in table.anchors] == [0, 2]
    assert not table.redo()
    table.tap(4, 9.0)
    assert not table.can_redo()


def test_un_cambio_que_no_cambia_nada_no_entra_en_la_historia():
    table = SyncTable(3, [SyncAnchor(0, 1.0, ORIGIN_MANUAL)])
    assert not table.move(0, 1.0)
    assert not table.remove(2)
    assert not table.can_undo()


def test_armar_o_vaciar_la_tabla_es_un_solo_paso():
    table = SyncTable(4)
    assert table.replace_all(arm_from_downbeats(4, [1.0, 2.0, 3.0, 4.0]))
    assert len(table.anchors) == 4
    assert table.replace_all([])
    assert table.undo() and len(table.anchors) == 4
    assert table.undo() and table.anchors == ()


def test_el_archivo_guarda_y_devuelve_las_mismas_anclas(tmp_path):
    path = tmp_path / "score" / "omr.sync.json"
    anchors = (SyncAnchor(0, 1.2345, ORIGIN_AUTO), SyncAnchor(3, 9.5, ORIGIN_MANUAL))
    write_sync_file(path, 12, anchors)
    loaded = read_sync_file(path)
    assert loaded.measure_count == 12 and loaded.anchors == anchors
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("text", ["no es json", '{"version": 9, "measure_count": 1, "anchors": []}',
                                  '{"version": 1, "measure_count": 1}'])
def test_un_archivo_ilegible_da_un_error_con_codigo(tmp_path, text):
    path = tmp_path / "omr.sync.json"
    path.write_text(text)
    with pytest.raises(ScoreSyncError) as error:
        read_sync_file(path)
    assert error.value.info.code == "score-sync-unreadable"


def test_no_poder_guardar_da_un_error_con_codigo(tmp_path):
    blocker = tmp_path / "bloqueo"
    blocker.write_text("")
    with pytest.raises(ScoreSyncError) as error:
        write_sync_file(blocker / "omr.sync.json", 3, ())
    assert error.value.info.code == "score-sync-unsaveable"


def test_los_tiempos_fuertes_se_leen_de_markers_json(tmp_path):
    path = tmp_path / "markers.json"
    path.write_text('{"version": 1, "markers": [], "loops": [], '
                    '"downbeats": [{"id": "d-2", "time": 3.5}, {"id": "d-1", "time": 1.5}]}')
    assert read_downbeats(path) == [1.5, 3.5]
    assert read_downbeats(tmp_path / "falta.json") == [] and read_downbeats(None) == []
    path.write_text("{")
    assert read_downbeats(path) == []


def test_armar_con_tempo_constante_deja_el_cursor_casi_exacto_desde_los_dos_origenes():
    """Con tempo constante (100 por minuto, empezando a los 3 s) el armado no debe agregar error propio: la cifra de
    2,85 compases que se midió en el rubato es la de NO armar (una recta sola), no la del armado."""
    def seconds_of(quarters):
        return 3.0 + np.asarray(quarters, dtype=float) * 0.6

    def worst_error(clock):
        starts = seconds_of(MEASURE_QUARTERS)
        return max(abs(measure_position(clock, MEASURE_QUARTERS, float(seconds))
                       - float(np.interp(seconds, starts, np.arange(MEASURES))))
                   for seconds in np.linspace(starts[0], starts[-1], 2000))

    from_downbeats = arm_from_downbeats(MEASURES, list(seconds_of(MEASURE_QUARTERS)))
    beats = tuple(float(value) for value in seconds_of(np.arange(0, MEASURES * QUARTERS_PER_MEASURE + 1.0)))
    grid = TempoGrid(beats, tuple((index * QUARTERS_PER_MEASURE, QUARTERS_PER_MEASURE) for index in range(MEASURES)))
    from_grid = arm_from_grid(MEASURES, grid)
    assert len(from_downbeats) == MEASURES and len(from_grid) == MEASURES
    assert worst_error(sync_clock(from_downbeats, MEASURE_QUARTERS)) < 0.05
    assert worst_error(sync_clock(from_grid, MEASURE_QUARTERS)) < 0.05
