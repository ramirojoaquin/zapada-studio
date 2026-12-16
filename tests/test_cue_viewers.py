"""Upcoming only adds the closing cue on the drawing of the instrument: the notation views (Roll, Falling and the
lanes) draw the same with it on and off, and the keyboard shows a rounded rectangle closing onto the next key."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRectF

from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.approach_cues import DEFAULT_CUE_SECONDS, UPCOMING, CueMode, KeySpot, RingTargets, paint_cues


@pytest.mark.parametrize("module_name, class_name", [("piano.piano_roll", "PianoRollScene"),
                                                     ("piano.falling_roll", "FallingRollScene"),
                                                     ("roll_lane", "RollLane")])
def test_the_notation_views_do_not_know_the_upcoming_state(module_name, class_name):
    import importlib

    module = importlib.import_module(f"zapada.app.viewers.{module_name}")
    assert hasattr(module, class_name)
    assert not hasattr(module, "UPCOMING") and not hasattr(module, "without_upcoming")


@pytest.mark.parametrize("mode", [CueMode.OFF, CueMode.FADE, CueMode.RING])
def test_the_keyboard_closes_a_rounded_rectangle_onto_the_next_key_and_clears_it_at_the_hit(mode):
    key = QRectF(40, 10, 18, 90)
    targets = RingTargets(np.array([1.0, 3.0]), ((60,), (62,)))
    places = {(60,): KeySpot(key), (62,): KeySpot(QRectF(60, 10, 18, 90))}
    UPCOMING.seconds = DEFAULT_CUE_SECONDS

    def count(now: float) -> int:
        batch = QuadBatch()
        return paint_cues(batch, targets, places, now, mode=mode)

    expected = 0 if mode == CueMode.OFF else 1
    assert count(0.4) == 0
    assert count(0.7) == expected
    assert count(0.999) == expected
    assert count(1.0) == 0 and count(1.2) == 0
