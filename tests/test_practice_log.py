"""Historial de práctica: tiempo total y semanal, racha de días, resumen por loop y el archivo practice.json."""
import json
from datetime import date, timedelta

import pytest

from zapada.app.work.practice_log import (
    PracticeData,
    PracticeEntry,
    PracticeLogError,
    PracticeSettings,
    day_streak,
    read_practice_file,
    summarize_loops,
    total_seconds,
    week_seconds,
    write_practice_file,
)
from zapada.audio.click import ClickSettings

HOY = date(2026, 12, 8)


def tramo(dias_atras, segundos=60.0, loop=None, **extra):
    return PracticeEntry(HOY - timedelta(days=dias_atras), segundos, 100, loop, **extra)


def test_tiempo_total_y_de_la_semana():
    entradas = [tramo(0, 100), tramo(6, 50), tramo(7, 1000)]
    assert total_seconds(entradas) == 1150
    assert week_seconds(entradas, HOY) == 150


def test_racha_cuenta_dias_seguidos_y_se_corta_con_un_hueco():
    assert day_streak([tramo(0), tramo(1), tramo(2), tramo(4)], HOY) == 3
    assert day_streak([], HOY) == 0


def test_la_racha_sigue_viva_si_hoy_todavia_no_se_practico():
    assert day_streak([tramo(1), tramo(2)], HOY) == 2
    assert day_streak([tramo(2), tramo(3)], HOY) == 0


def test_resumen_por_loop_junta_tramos_y_calcula_la_precision():
    entradas = [tramo(0, 30, (1.0, 2.0), chords_ok=3, chords_total=4),
                tramo(1, 30, (1.0004, 2.0), chords_ok=1, chords_total=4),
                tramo(1, 10)]
    resumen = summarize_loops(entradas)
    assert [fila.loop for fila in resumen] == [(1.0, 2.0), None]
    assert resumen[0].seconds == 60 and resumen[0].chord_accuracy == 50.0
    assert resumen[1].chord_accuracy is None


def test_archivo_inexistente_es_historial_vacio(tmp_path):
    datos = read_practice_file(tmp_path / "practice.json")
    assert datos.entries == [] and datos.settings.click == ClickSettings()


def test_ida_y_vuelta_del_archivo(tmp_path):
    ruta = tmp_path / "Transcripcion" / "practice.json"
    original = PracticeData(PracticeSettings(ClickSettings(True, 55, True, 2, 90.0), 45),
                            [tramo(0, 12.34, (1.5, 3.25), hits=5, wrong=1, chords_ok=4, chords_total=5)])
    write_practice_file(ruta, original)
    leido = read_practice_file(ruta)
    assert leido.settings == original.settings
    assert leido.entries == [PracticeEntry(HOY, 12.3, 100, (1.5, 3.25), 5, 1, 4, 5)]
    assert not ruta.with_name("practice.json.tmp").exists()


def test_archivo_roto_o_de_otra_version_da_error_con_codigo(tmp_path):
    ruta = tmp_path / "practice.json"
    ruta.write_text("{no es json")
    with pytest.raises(PracticeLogError) as error:
        read_practice_file(ruta)
    assert error.value.info.code == "practice-unreadable"
    ruta.write_text(json.dumps({"version": 9}))
    with pytest.raises(PracticeLogError) as otra:
        read_practice_file(ruta)
    assert otra.value.info.code == "practice-version-unsupported"
