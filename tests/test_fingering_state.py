"""Fingers without a window: the note index computes them once and recomputes them if the hand changes; the
value is
saved in view.json per work and the viewer bar starts turned off."""
from __future__ import annotations

import json

import numpy as np
import pytest

from zapada.app.viewers.note_index import HAND_LEFT, HandNoteIndex
from zapada.app.work.stage_bars import RollControls
from zapada.works.view_state import (
    DEFAULT_FINGERING_VISIBLE,
    ViewSettings,
    ViewStateError,
    read_view_file,
    write_view_file,
)

SCALE = [{"pitch": pitch, "start": 0.5 * step, "end": 0.5 * step + 0.4, "velocity": 90, "hand": "R"}
         for step, pitch in enumerate([60, 62, 64, 65, 67])]


def test_the_fingers_are_computed_once_and_recomputed_if_the_hand_changes() -> None:
    index = HandNoteIndex(SCALE)
    first = index.fingers()
    assert first.tolist() == [1, 2, 3, 4, 5]
    assert index.fingers() is first
    index.set_hands(np.array([0, 1, 2, 3, 4]), HAND_LEFT)
    second = index.fingers()
    assert second is not first
    assert second.tolist() != first.tolist() and all(1 <= finger <= 5 for finger in second.tolist())


def test_notes_without_a_hand_carry_no_finger() -> None:
    index = HandNoteIndex([{"pitch": 60, "start": 0.0, "end": 1.0, "velocity": 90, "hand": None}])
    assert index.fingers().tolist() == [0]


def test_view_json_saves_and_reads_the_fingers(tmp_path) -> None:
    path = tmp_path / "view.json"
    assert DEFAULT_FINGERING_VISIBLE is False
    assert read_view_file(path).is_fingering_visible is False
    write_view_file(path, ViewSettings(is_fingering_visible=True))
    assert json.loads(path.read_text())["roll"]["fingering_visible"] is True
    assert read_view_file(path).is_fingering_visible is True


def test_view_json_rejects_an_invalid_fingers_value(tmp_path) -> None:
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"fingering_visible": "si"}}))
    with pytest.raises(ViewStateError):
        read_view_file(path)


def test_the_bar_starts_with_the_fingers_off(qtbot) -> None:
    toolbar = RollControls()
    qtbot.addWidget(toolbar.fingering_check)
    assert toolbar.fingering_check.isChecked() is DEFAULT_FINGERING_VISIBLE
    assert "Right click: reset" in toolbar.fingering_check.toolTip()
