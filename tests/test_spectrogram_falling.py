"""Espectrograma en la vista de notas que caen: bins a columnas de teclas y tiempo a altura."""
import numpy as np
import pytest

from zapada.app.viewers.piano.spectrogram import (
    SpectrogramInfo,
    bin_columns,
    bin_pitches,
    falling_tiles,
    key_centers,
    time_to_y,
)
from zapada.instruments.keyboard_geometry import KeyGeometry, ManualAlignment, VideoRect

INFO = SpectrogramInfo(duration=120.0, pixels_per_second=40.0, tile_seconds=60.0, tiles=("a.png", "b.png"))
# Teclado de un video de 1920 px: centro de La0 en 3,4 px y paso de 37,35 px por tecla blanca.
MANUAL = ManualAlignment(-15.275 / 1920, (-15.275 + 52 * 37.35) / 1920)


def centers_of(geometry: KeyGeometry) -> np.ndarray:
    pitches = range(21, 109)
    return key_centers([geometry.edge_position(p, "left") for p in pitches],
                       [geometry.edge_position(p, "right") for p in pitches])


def test_bin_pitches_centers_the_middle_bin_on_the_note_pitch():
    pitches = bin_pitches(INFO)
    assert len(pitches) == 88 * 3
    assert pitches[1] == pytest.approx(21.0)
    assert pitches[3 * (60 - 21) + 1] == pytest.approx(60.0)
    assert np.allclose(np.diff(pitches), 1 / 3)


@pytest.mark.parametrize("make_geometry", [
    lambda: KeyGeometry.full(1760),
    lambda: KeyGeometry.manual(1920, MANUAL, VideoRect(0, 0, 1920, 1080)),
    lambda: KeyGeometry.manual(1200, MANUAL, VideoRect(40, 0, 1000, 562)),
], ids=["completo", "manual", "manual con video reducido"])
def test_the_central_bin_of_each_note_covers_the_center_of_its_key(make_geometry):
    geometry = make_geometry()
    left, right = bin_columns(INFO, centers_of(geometry), geometry.width)
    for pitch in range(21, 109):
        key = geometry.key(pitch)
        if key.width <= 0:
            continue
        index = 3 * (pitch - 21) + 1
        center = (geometry.edge_position(pitch, "left") + geometry.edge_position(pitch, "right")) / 2
        assert left[index] <= center + 1e-9 <= right[index] + 1e-9 or right[index] == geometry.width
        assert key.x - 1e-6 <= left[index] and right[index] <= key.right + 1e-6 + 0.5 * geometry.white_key_width


def test_the_bins_do_not_overlap_and_run_from_left_to_right():
    geometry = KeyGeometry.manual(1920, MANUAL, VideoRect(0, 0, 1920, 1080))
    left, right = bin_columns(INFO, centers_of(geometry), geometry.width)
    assert np.all(right >= left)
    assert np.all(left[1:] >= right[:-1] - 1e-9)
    assert left.min() >= 0 and right.max() <= geometry.width


def test_the_columns_follow_the_different_width_of_white_and_black_keys():
    geometry = KeyGeometry.full(1760)
    left, right = bin_columns(INFO, centers_of(geometry), geometry.width)
    black_index, white_index = 3 * (61 - 21) + 1, 3 * (60 - 21) + 1
    assert geometry.key(61).is_black and not geometry.key(60).is_black
    black_center = (left[black_index] + right[black_index]) / 2
    assert black_center == pytest.approx(geometry.key(61).center, abs=geometry.key(61).width / 2)
    assert (right[white_index] - left[white_index]) != pytest.approx(right[black_index] - left[black_index])


def test_time_to_y_puts_the_present_at_the_bottom_and_the_future_at_the_top():
    assert time_to_y(10.0, 10.0, 400.0, 4.0) == 400.0
    assert time_to_y(12.0, 10.0, 400.0, 4.0) == pytest.approx(200.0)
    assert time_to_y(14.0, 10.0, 400.0, 4.0) == pytest.approx(0.0)


def test_falling_tiles_crops_the_tile_to_the_window_and_orients_the_time():
    geometry = KeyGeometry.full(1760)
    left, right = bin_columns(INFO, centers_of(geometry), geometry.width)
    tiles = falling_tiles(INFO, {1: 2400}, left, right, now=61.0, height=400.0, lookahead=4.0)
    assert [tile.index for tile in tiles] == [1]
    tile = tiles[0]
    assert tile.rects[:, 1] == pytest.approx(0.0)
    assert (tile.rects[:, 1] + tile.rects[:, 3]) == pytest.approx(400.0)
    assert tile.uvs[:, 1] == pytest.approx((65.0 - 60.0) / 60.0)
    assert tile.uvs[:, 3] == pytest.approx((61.0 - 60.0) / 60.0)
    assert falling_tiles(INFO, {0: 2400}, left, right, now=61.0, height=400.0, lookahead=4.0) == []


def test_falling_tiles_cuts_the_tile_at_the_present_and_at_the_end_of_the_audio():
    left, right = bin_columns(INFO, centers_of(KeyGeometry.full(1760)), 1760.0)
    tile = falling_tiles(INFO, {0: 2400}, left, right, now=58.0, height=400.0, lookahead=4.0)[0]
    assert tile.rects[0, 1] == pytest.approx(time_to_y(60.0, 58.0, 400.0, 4.0))
    short = falling_tiles(INFO, {1: 200}, left, right, now=62.0, height=400.0, lookahead=4.0)[0]
    assert short.rects[0, 1] == pytest.approx(time_to_y(65.0, 62.0, 400.0, 4.0))
    assert short.uvs[0, 1] == pytest.approx(1.0)


def test_each_bin_reads_its_own_tile_row_with_the_lowest_at_the_bottom():
    left, right = bin_columns(INFO, centers_of(KeyGeometry.full(1760)), 1760.0)
    tile = falling_tiles(INFO, {0: 2400}, left, right, now=0.0, height=400.0, lookahead=4.0)[0]
    rows = 88 * 3
    assert tile.uvs[0, 0] == pytest.approx((rows - 1) / rows)
    assert tile.uvs[0, 2] == pytest.approx(1.0)
