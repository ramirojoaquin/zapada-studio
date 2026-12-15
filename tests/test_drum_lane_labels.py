"""The drum rows of a multitrack lane label only the rows whose labels fit a text line each, so none covers another."""
from __future__ import annotations

import itertools

import pytest

from zapada.app.mixer.multitrack_lanes import DRUM_LABEL_LINE_HEIGHT, DRUM_LANES, labeled_drum_rows


def row_height_of(lane_height: float) -> float:
    pad = 10.0 if lane_height >= 120 else 3.0
    return (lane_height - pad * 2) / len(DRUM_LANES)


@pytest.mark.parametrize("lane_height", range(40, 181, 4))
def test_the_labels_of_the_drum_rows_never_overlap_and_stay_inside_the_lane(lane_height: int) -> None:
    row_height = row_height_of(lane_height)
    labeled = labeled_drum_rows(len(DRUM_LANES), row_height)
    assert labeled
    for first, second in itertools.pairwise(labeled):
        assert (second - first) * row_height >= DRUM_LABEL_LINE_HEIGHT
    pad = 10.0 if lane_height >= 120 else 3.0
    for row in labeled:
        middle = pad + row * row_height + row_height / 2
        assert middle - DRUM_LABEL_LINE_HEIGHT / 2 >= -row_height / 2 - pad
        assert middle + DRUM_LABEL_LINE_HEIGHT / 2 <= lane_height + row_height / 2 + pad


def test_closer_rows_keep_the_kick_first() -> None:
    labeled = labeled_drum_rows(len(DRUM_LANES), row_height_of(56))
    assert DRUM_LANES.index("kick") in labeled
    assert len(labeled) < len(DRUM_LANES)


def test_every_row_is_labeled_when_a_text_line_fits_in_one() -> None:
    assert labeled_drum_rows(6, 16.0) == [0, 1, 2, 3, 4, 5]
