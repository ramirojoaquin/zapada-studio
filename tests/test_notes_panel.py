"""Piezas sin ventana del panel Notes: cómo se apilan las anotaciones del pentagrama y el texto de "Sonando"."""
from __future__ import annotations

from zapada.app.viewers.score.chord_panel import describe_sounding
from zapada.app.viewers.score.static_staff import MIN_LABEL_GAP, stack_label_positions


def test_labels_far_apart_stay_at_their_heads():
    assert stack_label_positions([10.0, 60.0, 120.0], 200.0) == [10.0, 60.0, 120.0]


def test_close_labels_are_pushed_down_to_the_minimum_gap():
    assert stack_label_positions([50.0, 52.0, 55.0], 300.0) == [50.0, 50.0 + MIN_LABEL_GAP, 50.0 + 2 * MIN_LABEL_GAP]


def test_labels_past_the_bottom_climb_back_up_together():
    positions = stack_label_positions([90.0, 92.0, 94.0], 100.0)
    assert positions == [100.0 - 2 * MIN_LABEL_GAP, 100.0 - MIN_LABEL_GAP, 100.0]


def test_no_labels():
    assert stack_label_positions([], 100.0) == []


def test_sounding_counts_played_and_pedal_notes():
    assert describe_sounding(1, 0) == "1 played"
    assert describe_sounding(7, 0) == "7 played"
    assert describe_sounding(1, 4) == "1 played · 4 with pedal"
    assert describe_sounding(0, 3) == "3 with pedal"
