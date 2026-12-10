"""The viewers rebuild what they draw when the work view hands them new notes, even when the new index has as many
notes as the old one and the old one was already freed (VIS-02)."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from PySide6.QtGui import QColor

from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.song_viewers import SongViewers
from zapada.app.viewers.winds.fingering_lines import VALVES_VIEWER
from zapada.app.viewers.winds.fingering_viewers import FingeringViewers
from zapada.audio.playback_clock import PlaybackClock


@pytest.fixture(autouse=True)
def application(qapp):
    return qapp


def one_note(pitch: int) -> HandNoteIndex:
    return HandNoteIndex([{"pitch": pitch, "start": 1.0, "end": 1.5, "velocity": 100, "hand": None}])


def test_drums_and_voice_rebuild_with_a_new_index_of_the_same_size():
    stage = MagicMock()
    viewers = SongViewers(stage, MagicMock())
    for pitch in (36, 38, 42):
        viewers._apply_drums(None, one_note(pitch))
        viewers._apply_voice(None, None, one_note(pitch + 24), 0)
    assert stage.drums.set_hits.call_count == 3
    assert stage.voice.set_voice.call_count == 3
    assert [int(call.args[0].pitches[0]) for call in stage.voice.set_voice.call_args_list] == [60, 62, 66]


def test_fingering_rebuilds_with_a_new_index_of_the_same_size(monkeypatch):
    viewers = FingeringViewers(PlaybackClock())
    canvas = MagicMock()
    monkeypatch.setitem(viewers.canvases, VALVES_VIEWER, canvas)
    monkeypatch.setitem(viewers.option_widgets, VALVES_VIEWER, MagicMock())
    for pitch in (60, 62, 64):
        viewers.apply(VALVES_VIEWER, one_note(pitch), "trumpet", 0, QColor("red"))
    assert canvas.set_line.call_count == 3
