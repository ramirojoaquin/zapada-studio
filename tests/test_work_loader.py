"""Reading the note sources in separate processes: correct data and errors reported, never swallowed."""
from __future__ import annotations

import json
import os
from concurrent.futures.process import BrokenProcessPool

import numpy as np
import pytest

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HandNoteIndex, NoteIndex, build_note_arrays
from zapada.app.work import work_loader
from zapada.app.work.work_loader import background_process_count, load_work_sources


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


def test_the_processes_leave_room_on_the_machine():
    assert background_process_count(24) == 2
    assert background_process_count(8) == 1
    assert background_process_count(None) == 1


def test_the_arrays_give_the_same_index_as_the_notes():
    notes = [dict(note, hand=hand) for note, hand in zip(NOTES, ("L", "R"), strict=True)]
    direct = HandNoteIndex(notes)
    rebuilt = HandNoteIndex.from_arrays(build_note_arrays(notes))
    assert len(rebuilt) == len(direct) == 2
    for name in ("starts", "ends", "pitches", "hands"):
        assert np.array_equal(getattr(rebuilt, name), getattr(direct, name))
    assert len(NoteIndex.from_arrays(build_note_arrays(NOTES))) == 2


def test_loads_good_sources_and_reports_the_broken_ones(tmp_path):
    good = tmp_path / "midi" / "audio.notes.json"
    broken = tmp_path / "midi" / "omr.notes.json"
    tempo = tmp_path / "score" / "audio.tempo.json"
    write_notes(good, NOTES)
    write_notes(broken, NOTES, version=7)
    tempo.parent.mkdir(parents=True)
    tempo.write_text("{roto", encoding="utf-8")
    loaded = load_work_sources([("audio", good, tempo), ("omr", broken, tmp_path / "score" / "omr.tempo.json")])
    assert [source.name for source in loaded.sources] == ["audio"]
    source = loaded.sources[0]
    assert set(source.arrays.hands.tolist()) == {HAND_LEFT, HAND_RIGHT}
    assert source.pedal == [{"start": 0.0, "end": 1.0}]
    assert source.measure_times.size == 0
    assert "tempo-map-unreadable" in source.measures_error
    assert [failure.name for failure in loaded.failures] == ["omr"]
    assert loaded.failures[0].error.code == "notes-version-unsupported"
    assert loaded.failures[0].modified_ns == broken.stat().st_mtime_ns


def test_a_source_that_disappears_is_a_failure(tmp_path):
    missing = tmp_path / "midi" / "omr.notes.json"
    loaded = load_work_sources([("omr", missing, tmp_path / "omr.tempo.json")])
    assert loaded.sources == []
    assert loaded.failures[0].modified_ns == -1


def test_a_dead_process_is_replaced_and_the_reading_runs_again(tmp_path):
    notes = tmp_path / "midi" / "audio.notes.json"
    write_notes(notes, NOTES)
    pool = work_loader.process_pool()
    with pytest.raises(BrokenProcessPool):
        pool.submit(os._exit, 1).result()
    loaded = load_work_sources([("audio", notes, tmp_path / "audio.tempo.json")])
    assert [source.name for source in loaded.sources] == ["audio"]
    assert work_loader.process_pool() is not pool
