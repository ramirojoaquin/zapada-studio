"""Pauta y piano roll de una obra de partitura leen las mismas notas: clic real en una nota y notas encendidas."""
import json
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

pytest.importorskip("verovio")

from omr_tools.paths import resolve_omr_outputs  # noqa: E402
from omr_tools.pdf2midi import write_midi_and_notes  # noqa: E402
from piano_lab.app.clock import PlaybackClock  # noqa: E402
from piano_lab.app.score_timing import ScoreTiming, strip_repeat_suffix  # noqa: E402
from piano_lab.app.score_view import ScoreSources, ScoreView, build_clock  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def wait_for(application, condition, seconds=60.0):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        application.processEvents()
        time.sleep(0.01)
    assert condition()


@pytest.fixture
def work(application, tmp_path):
    outputs = resolve_omr_outputs(tmp_path)
    write_midi_and_notes(FIXTURE, outputs, "omr", tempo_override=90)
    roll = json.loads(outputs.notes.read_text(encoding="utf-8"))["notes"]
    view = ScoreView(PlaybackClock())
    view.resize(1000, 700)
    view.show()
    view.set_layout("pages")
    view.set_sources(ScoreSources(FIXTURE, None, outputs.midi, outputs.notes))
    wait_for(application, lambda: view.state == "ready" and view._current.engraved.layout == "pages")
    yield view, roll
    view.task.cancel()
    view.close()


def test_clicking_a_note_seeks_to_the_start_of_that_note_in_notes_json(work):
    view, roll = work
    starts = {note["score_id"]: note["start"] for note in roll}
    page = view._current.engraved.pages[view._shown_page]
    checked = 0
    for note_id, glyph in list(page.notes.items())[:6]:
        if strip_repeat_suffix(note_id) not in starts:
            continue
        seeks = []
        view.seek_requested.connect(seeks.append)
        point = view.view.mapFromScene(glyph.x, glyph.y)
        QTest.mouseClick(view.view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(point.x(), point.y()))
        view.seek_requested.disconnect(seeks.append)
        assert seeks, note_id
        assert seeks[0] == pytest.approx(starts[strip_repeat_suffix(note_id)], abs=1e-3), note_id
        checked += 1
    assert checked >= 3


def test_the_notes_lit_during_playback_are_the_active_notes_of_the_roll(work):
    view, roll = work
    end = max(note["end"] for note in roll)
    for step in range(1, 40):
        seconds = end * step / 40
        view.clock.observe(seconds)
        view.update_playhead(force=True)
        active = {strip_repeat_suffix(note["score_id"]) for note in roll if note["start"] <= seconds < note["end"]}
        assert {strip_repeat_suffix(note_id) for note_id in view.highlighted_ids} == active, seconds


def test_with_tempo_changes_the_staff_clock_and_the_roll_agree(application, tmp_path):
    changes = Path(__file__).parent / "fixtures" / "tempo-changes.musicxml"
    outputs = resolve_omr_outputs(tmp_path)
    write_midi_and_notes(changes, outputs, "notation")
    roll = json.loads(outputs.notes.read_text(encoding="utf-8"))["notes"]
    view = ScoreView(PlaybackClock())
    view.resize(1000, 700)
    view.show()
    view.set_layout("pages")
    view.set_sources(ScoreSources(changes, None, outputs.midi, outputs.notes))
    wait_for(application, lambda: view.state == "ready" and view._current.engraved.layout == "pages")
    timing = view._current.timing
    from_timemap = ScoreTiming(view._current.engraved.timemap, build_clock(view._current.engraved.timemap,
                                                                           ScoreSources(changes, None, outputs.midi)))
    for note in roll:
        assert from_timemap.start_seconds(note["score_id"]) == pytest.approx(note["start"], abs=1e-3)
        assert timing.start_seconds(note["score_id"]) == pytest.approx(note["start"], abs=1e-3)
    assert [seconds for _id, seconds in from_timemap.measures] == pytest.approx([0.0, 4.0, 6.0, 6.0 + 240 / 184], abs=1e-3)
    view.task.cancel()
    view.close()
