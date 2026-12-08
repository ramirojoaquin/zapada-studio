"""Clic y cuenta previa: la grilla de pulsos con cambio de tempo, la velocidad de reproducción y el loop."""
import json

import numpy as np
import pytest

from zapada.audio.click import (
    ClickGrid,
    ClickTrack,
    build_click_grid,
    grid_from_bpm,
    grid_from_downbeats,
    read_tempo_grid_file,
)
from zapada.errors import CodedError

RATE = 48000
BLOCK = 480


def grilla_con_cambio_de_tempo() -> ClickGrid:
    """2 compases de 4 pulsos cada 0,5 s y 2 compases a 0,25 s por pulso."""
    primeros = np.arange(8) * 0.5
    despues = 4.0 + np.arange(8) * 0.25
    return ClickGrid(np.concatenate([primeros, despues]), np.arange(16) % 4 == 0)


def golpes_de(track, position, speed, blocks):
    """Instantes de salida (segundos) en que empieza cada golpe, hallados donde la señal pasa de 0 a distinto de 0."""
    onsets = []
    previous = 0.0
    for index in range(blocks):
        out = np.zeros((2, BLOCK), dtype=np.float32)
        track.render(out, position + index * BLOCK * speed / RATE, speed)
        for frame, value in enumerate(out[0]):
            if value != 0.0 and previous == 0.0:
                onsets.append((index * BLOCK + frame) / RATE)
            previous = float(value)
    return onsets


def clic_activo(grid) -> ClickTrack:
    track = ClickTrack(RATE)
    track.set_grid(grid)
    track.is_enabled = True
    return track


def test_los_golpes_caen_en_los_pulsos_a_velocidad_normal():
    golpes = golpes_de(clic_activo(grid_from_bpm(120, 10.0)), 0.0, 1.0, 400)
    assert len(golpes) == 8
    assert np.diff(golpes) == pytest.approx(0.5, abs=3 / RATE)


def test_a_media_velocidad_los_golpes_se_separan_el_doble():
    golpes = golpes_de(clic_activo(grid_from_bpm(120, 10.0)), 0.0, 0.5, 400)
    assert np.diff(golpes) == pytest.approx(1.0, abs=3 / RATE)


def test_el_cambio_de_tempo_de_la_obra_se_sigue_a_cualquier_velocidad():
    for velocidad in (1.0, 0.5):
        blocks = int(2.5 / velocidad * RATE / BLOCK)
        golpes = golpes_de(clic_activo(grilla_con_cambio_de_tempo()), 2.0, velocidad, blocks)
        pasos = np.diff(golpes)
        assert pasos[0] == pytest.approx(0.5 / velocidad, abs=3 / RATE)
        assert pasos[-1] == pytest.approx(0.25 / velocidad, abs=3 / RATE)


def test_el_primer_tiempo_de_cada_compas_suena_mas_agudo():
    track = clic_activo(grid_from_bpm(120, 10.0))
    out = np.zeros((2, RATE), dtype=np.float32)
    track.render(out, 0.0, 1.0)
    acento = np.abs(np.fft.rfft(out[0, :1200])).argmax()
    comun = np.abs(np.fft.rfft(out[0, 24000:25200])).argmax()
    assert acento > comun


def test_apagado_o_sin_volumen_no_suena():
    track = clic_activo(grid_from_bpm(120, 10.0))
    track.is_enabled = False
    out = np.zeros((2, BLOCK), dtype=np.float32)
    track.render(out, 0.0, 1.0)
    assert not out.any()
    track.is_enabled = True
    track.gain = 0.0
    track.render(out, 0.0, 1.0)
    assert not out.any()


def test_el_golpe_que_cruza_el_borde_del_bloque_sigue_en_el_siguiente():
    track = clic_activo(ClickGrid(np.array([0.0]), np.array([False])))
    primero = np.zeros((2, 100), dtype=np.float32)
    track.render(primero, 0.0, 1.0)
    segundo = np.zeros((2, 100), dtype=np.float32)
    track.render(segundo, 100 / RATE, 1.0)
    assert segundo[0].any()


def test_el_loop_vuelve_de_b_a_a_dentro_del_bloque():
    track = clic_activo(ClickGrid(np.array([1.0, 2.0]), np.array([True, True])))
    track.set_loop(1.0, 2.0)
    out = np.zeros((2, 4800), dtype=np.float32)
    track.render(out, 2.0 - 0.05, 1.0)
    assert np.flatnonzero(out[0])[0] == pytest.approx(0.05 * RATE, abs=2)


def test_cuenta_previa_con_el_tempo_de_la_obra_y_la_velocidad():
    track = ClickTrack(RATE)
    track.set_grid(grid_from_bpm(120, 20.0))
    assert track.start_count_in(1, 0.0, 0.5)
    usados = 0
    while track.is_counting_in():
        usados += track.render_count_in(np.zeros((2, BLOCK), dtype=np.float32), 0)
    assert usados == 4 * RATE


def test_cuenta_previa_toca_un_golpe_por_pulso():
    track = ClickTrack(RATE)
    track.set_grid(grid_from_bpm(120, 20.0))
    track.start_count_in(2, 0.0, 1.0)
    out = np.zeros((2, 4 * RATE), dtype=np.float32)
    usados = track.render_count_in(out, 0)
    assert usados == 4 * RATE
    golpes = [frame for frame in range(1, usados) if out[0, frame] != 0.0 and out[0, frame - 1] == 0.0]
    assert len(golpes) == 8
    assert not track.is_counting_in()


def test_la_cuenta_previa_necesita_grilla_y_se_cancela():
    track = ClickTrack(RATE)
    assert not track.start_count_in(1, 0.0, 1.0)
    track.set_grid(grid_from_bpm(100, 20.0))
    assert track.start_count_in(1, 0.0, 1.0)
    track.cancel_count_in()
    assert not track.is_counting_in()


def test_grilla_de_primeros_tiempos_marcados_a_mano():
    grid = grid_from_downbeats([1.0, 3.0, 5.0], 10.0)
    assert grid.times[:5].tolist() == [1.0, 1.5, 2.0, 2.5, 3.0]
    assert int(grid.is_accent.sum()) == 3
    assert grid_from_downbeats([1.0], 10.0) is None


def test_prioridad_de_la_grilla_bpm_luego_manual_luego_mapa(tmp_path):
    tempo = tmp_path / "x.tempo.json"
    tempo.write_text(json.dumps({"beats": [0.0, 0.5, 1.0, 1.5], "measures": [{"start_beat": 0}, {"start_beat": 2}]}))
    assert build_click_grid(60.0, [1.0, 2.0], [tempo], 10.0).times[1] == 1.0
    assert build_click_grid(None, [1.0, 2.0], [tempo], 10.0).times[0] == 1.0
    mapa = build_click_grid(None, [], [tempo], 10.0)
    assert mapa.times.tolist() == [0.0, 0.5, 1.0, 1.5] and mapa.is_accent.tolist() == [True, False, True, False]
    assert build_click_grid(None, [], [tmp_path / "no.json"], 10.0) is None


def test_mapa_de_tempo_ilegible_da_error_con_codigo(tmp_path):
    roto = tmp_path / "roto.tempo.json"
    roto.write_text("{}")
    with pytest.raises(CodedError) as error:
        read_tempo_grid_file(roto)
    assert error.value.info.code == "tempo-map-unreadable"
