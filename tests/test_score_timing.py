"""Mapa de tiempos de la partitura al audio: relojes por cuadrícula y por MIDI, notas activas, inicios y errores."""
import json

import mido
import pytest

from piano_lab.app.score_timing import (
    QuarterClock, ScoreTiming, ScoreTimingError, TempoGrid, grid_clock, midi_clock, read_tempo_grid,
)

TIMEMAP = [
    {"measureOn": "m1", "on": ["a", "b"], "qstamp": 0},
    {"off": ["a"], "on": ["c"], "qstamp": 2},
    {"measureOn": "m2", "off": ["b", "c"], "on": ["d"], "qstamp": 4},
    {"off": ["d"], "qstamp": 8},
]


def test_el_reloj_interpola_entre_puntos_y_sigue_la_pendiente_fuera_de_ellos():
    clock = QuarterClock([0, 4, 8], [10.0, 12.0, 18.0])
    assert clock.seconds_at(2) == pytest.approx(11.0)
    assert clock.seconds_at(6) == pytest.approx(15.0)
    assert clock.seconds_at(10) == pytest.approx(21.0)
    assert clock.seconds_at(-2) == pytest.approx(9.0)
    assert clock.quarter_at(15.0) == pytest.approx(6.0)


def test_la_cuadricula_respeta_el_pulso_del_interprete_dentro_de_cada_compas():
    grid = TempoGrid(beats=(5.0, 6.0, 8.0, 9.0, 10.0, 12.0), measures=((0, 2), (2, 2)))
    clock = grid_clock([0.0, 4.0], 8.0, grid)
    assert clock.seconds_at(0) == pytest.approx(5.0)
    assert clock.seconds_at(2) == pytest.approx(6.0)
    assert clock.seconds_at(4) == pytest.approx(8.0)
    assert clock.seconds_at(6) == pytest.approx(9.0)
    assert clock.seconds_at(8) == pytest.approx(10.0)


def test_una_cuadricula_con_otro_numero_de_compases_toma_cada_pulso_como_una_negra():
    grid = TempoGrid(beats=(1.0, 2.0, 4.0), measures=((0, 2),))
    clock = grid_clock([0.0, 2.0, 4.0], 6.0, grid)
    assert clock.seconds_at(1) == pytest.approx(2.0)
    assert clock.seconds_at(2) == pytest.approx(4.0)


def test_las_notas_activas_siguen_al_audio_hacia_adelante_y_tras_un_salto_atras():
    timing = ScoreTiming(TIMEMAP, QuarterClock([0, 8], [10.0, 26.0]))
    assert timing.active_ids(9.0) == frozenset()
    assert timing.active_ids(10.0) == {"a", "b"}
    assert timing.active_ids(14.5) == {"b", "c"}
    assert timing.active_ids(18.0) == {"d"}
    assert timing.active_ids(11.0) == {"a", "b"}
    assert timing.active_ids(30.0) == frozenset()


def test_mientras_nada_cambia_devuelve_el_mismo_conjunto():
    timing = ScoreTiming(TIMEMAP, QuarterClock([0, 8], [0.0, 8.0]))
    assert timing.active_ids(0.5) is timing.active_ids(1.5)


def test_inicio_de_notas_y_compases_y_compas_en_un_instante():
    timing = ScoreTiming(TIMEMAP, QuarterClock([0, 8], [10.0, 26.0]))
    assert timing.start_seconds("c") == pytest.approx(14.0)
    assert timing.start_seconds("m2") == pytest.approx(18.0)
    assert timing.start_seconds("desconocido") is None
    assert timing.measure_at(9.0) is None
    assert timing.measure_at(17.9) == "m1"
    assert timing.measure_at(18.0) == "m2"
    assert timing.onsets() == pytest.approx([10.0, 14.0, 18.0])
    assert timing.end_seconds == pytest.approx(26.0)


def test_el_reloj_del_midi_aplica_los_cambios_de_tempo(tmp_path):
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("set_tempo", tempo=500000, time=0))
    track.append(mido.MetaMessage("set_tempo", tempo=1000000, time=960))
    midi.tracks.append(track)
    path = tmp_path / "a.mid"
    midi.save(str(path))
    clock = midi_clock(path, 6.0)
    assert clock.seconds_at(2) == pytest.approx(1.0)
    assert clock.seconds_at(4) == pytest.approx(3.0)
    assert clock.seconds_at(6) == pytest.approx(5.0)


def test_un_midi_sin_tempo_usa_120_negras_por_minuto(tmp_path):
    midi = mido.MidiFile(ticks_per_beat=480)
    midi.tracks.append(mido.MidiTrack())
    path = tmp_path / "b.mid"
    midi.save(str(path))
    assert midi_clock(path, 4.0).seconds_at(4) == pytest.approx(2.0)


def test_leer_el_mapa_de_tempo_y_sus_errores(tmp_path):
    path = tmp_path / "a.tempo.json"
    path.write_text(json.dumps({"beats": [1.0, 2.0, 3.0], "measures": [{"start_beat": 0, "beats": 2}]}))
    grid = read_tempo_grid(path)
    assert grid.beats == (1.0, 2.0, 3.0) and grid.measures == ((0, 2),)
    path.write_text("no es json")
    with pytest.raises(ScoreTimingError) as error:
        read_tempo_grid(path)
    assert error.value.info.code == "tempo-map-unreadable"
    with pytest.raises(ScoreTimingError):
        read_tempo_grid(tmp_path / "falta.json")


def test_interpolate_anchor_advances_linearly_between_notes_of_the_same_system():
    from piano_lab.app.score_timing import interpolate_anchor
    times = [0.0, 2.0, 4.0]
    anchors = [(100.0, 0), (200.0, 0), (400.0, 1)]
    assert interpolate_anchor(times, anchors, -1.0) == (100.0, 0)
    assert interpolate_anchor(times, anchors, 1.0) == (150.0, 0)
    assert interpolate_anchor(times, anchors, 2.0) == (200.0, 0)
    assert interpolate_anchor(times, anchors, 3.0) == (200.0, 0)  # el siguiente punto es de otro sistema
    assert interpolate_anchor(times, anchors, 9.0) == (400.0, 1)


NOTE_EVENTS = [
    {"score_id": "a", "start": 10.0, "end": 14.0},
    {"score_id": "b-rend1", "start": 10.0, "end": 18.0},
    {"score_id": "d", "start": 18.0, "end": 26.0},
]


def test_con_las_notas_de_notes_json_la_pauta_enciende_y_salta_a_esas_notas():
    timing = ScoreTiming(TIMEMAP, QuarterClock([0, 8], [10.0, 26.0]), NOTE_EVENTS)
    assert timing.active_ids(9.0) == frozenset()
    assert timing.active_ids(12.0) == {"a", "b-rend1"}
    assert timing.active_ids(15.0) == {"b-rend1"}
    assert timing.active_ids(20.0) == {"d"}
    assert timing.start_seconds("a") == pytest.approx(10.0)
    assert timing.start_seconds("b") == pytest.approx(10.0)
    assert timing.start_seconds("c") is None
    assert timing.onsets() == pytest.approx([10.0, 18.0])
    assert timing.measure_at(19.0) == "m2"
