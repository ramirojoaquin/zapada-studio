"""Lectura de las fuentes de notas en procesos aparte: datos correctos y errores informados, nunca tragados."""
from __future__ import annotations

import json

import numpy as np
import pytest

from piano_lab.app import work_loader
from piano_lab.app.keyboard import HandNoteIndex
from piano_lab.app.note_index import HAND_LEFT, HAND_RIGHT, NoteIndex, build_note_arrays
from piano_lab.app.work_loader import background_process_count, load_work_sources


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


def write_notes(path, notes, version=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": version, "notes": notes, "pedal": [{"start": 0.0, "end": 1.0}]}),
                    encoding="utf-8")


NOTES = [
    {"start": 0.0, "end": 0.5, "pitch": 40, "velocity": 70},
    {"start": 0.1, "end": 0.6, "pitch": 76, "velocity": 80},
]


def test_los_procesos_dejan_margen_en_la_maquina():
    assert background_process_count(24) == 2
    assert background_process_count(8) == 1
    assert background_process_count(None) == 1


def test_los_arreglos_dan_el_mismo_indice_que_las_notas():
    notes = [dict(note, hand=hand) for note, hand in zip(NOTES, ("L", "R"))]
    direct = HandNoteIndex(notes)
    rebuilt = HandNoteIndex.from_arrays(build_note_arrays(notes))
    assert len(rebuilt) == len(direct) == 2
    for name in ("starts", "ends", "pitches", "hands"):
        assert np.array_equal(getattr(rebuilt, name), getattr(direct, name))
    assert len(NoteIndex.from_arrays(build_note_arrays(NOTES))) == 2


def test_carga_fuentes_buenas_y_avisa_las_rotas(tmp_path):
    good = tmp_path / "midi" / "audio.notes.json"
    broken = tmp_path / "midi" / "fused.notes.json"
    tempo = tmp_path / "score" / "audio.tempo.json"
    write_notes(good, NOTES)
    write_notes(broken, NOTES, version=7)
    tempo.parent.mkdir(parents=True)
    tempo.write_text("{roto", encoding="utf-8")
    loaded = load_work_sources([("audio", good, tempo), ("fused", broken, tmp_path / "score" / "fused.tempo.json")],
                               None)
    assert [source.name for source in loaded.sources] == ["audio"]
    source = loaded.sources[0]
    assert set(source.arrays.hands.tolist()) == {HAND_LEFT, HAND_RIGHT}
    assert source.pedal == [{"start": 0.0, "end": 1.0}]
    assert source.measure_times.size == 0
    assert "tempo" in source.measures_error
    assert [failure.name for failure in loaded.failures] == ["fused"]
    assert "version" in loaded.failures[0].error
    assert loaded.failures[0].modified_ns == broken.stat().st_mtime_ns
    assert not loaded.has_calibration


def test_una_fuente_que_desaparece_es_una_falla(tmp_path):
    missing = tmp_path / "midi" / "video.notes.json"
    loaded = load_work_sources([("video", missing, tmp_path / "video.tempo.json")], None)
    assert loaded.sources == []
    assert loaded.failures[0].modified_ns == -1


def test_la_calibracion_ausente_o_ilegible(tmp_path):
    absent = load_work_sources([], tmp_path / "video.notes.json")
    assert absent.has_calibration and absent.calibration is None and absent.calibration_error == ""
    unreadable = tmp_path / "broken.notes.json"
    unreadable.write_text("{roto", encoding="utf-8")
    broken = load_work_sources([], unreadable)
    assert broken.has_calibration and broken.calibration is None
    assert "ilegible" in broken.calibration_error
