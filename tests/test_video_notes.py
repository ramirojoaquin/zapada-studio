import numpy as np
import pytest

from piano_lab import video_notes as vn

LAYOUT = vn.KeyboardLayout()
FPS = 25.0
SPEED = 9.5


def draw_bar(frame, pitch, top, bottom, level=220):
    left, right = LAYOUT.key_extents()[pitch]
    frame[int(top):int(bottom) + 1, int(round(left)):int(round(right)) + 1] = level


def blank_frame():
    return np.zeros((490, 1920), dtype=np.uint8)


def test_find_run_bounds_reports_inclusive_runs():
    mask = np.zeros((2, 10), dtype=bool)
    mask[0, 2:5] = True
    mask[1, 0:2] = True
    rows, lefts, rights = vn.find_run_bounds(mask)
    assert list(rows) == [0, 1] and list(lefts) == [2, 0] and list(rights) == [4, 1]


def test_bar_edges_are_detected_with_kind():
    frame = blank_frame()
    draw_bar(frame, 60, 100, 200)
    runs = vn.extract_edge_runs(frame)
    kinds = {kind: y for y, _, _, kind in runs}
    assert vn.BOTTOM_EDGE in kinds and vn.TOP_EDGE in kinds
    assert kinds[vn.BOTTOM_EDGE] == pytest.approx(200, abs=1.5)
    assert kinds[vn.TOP_EDGE] == pytest.approx(100, abs=1.5)


def test_empty_frame_has_no_edges():
    assert vn.extract_edge_runs(blank_frame()) == []


def test_sparks_without_bar_support_are_ignored():
    frame = blank_frame()
    frame[300, 500:530] = 200
    assert vn.extract_edge_runs(frame) == []


@pytest.mark.parametrize("pitch", [21, 40, 60, 61, 73, 108])
def test_key_is_decoded_from_run_extent(pitch):
    left, right = LAYOUT.key_extents()[pitch]
    assert vn.locate_keys(LAYOUT, left, right) == (pitch,)


def test_cluster_sorted_times_splits_on_gaps():
    groups = vn.cluster_sorted_times(np.array([1.0, 1.01, 1.02, 2.0, 2.01]), 0.04)
    assert [len(group) for group in groups] == [3, 2]


def test_pairing_uses_first_end_before_next_start():
    notes = vn.pair_onsets_and_offsets({60: [1.0, 3.0]}, {60: [1.5, 3.4]}, 10.0)
    assert [(n["start"], n["end"]) for n in notes] == [(1.0, 1.5), (3.0, 3.4)]
    assert notes[0]["velocity"] is None and notes[0]["hand"] is None


def test_missing_end_falls_back_to_short_note():
    notes = vn.pair_onsets_and_offsets({60: [1.0]}, {}, 10.0)
    assert notes[0]["end"] == pytest.approx(1.0 + vn.FALLBACK_NOTE_SECONDS)


def test_falling_bar_gives_note_with_subframe_timing():
    # La barra cae SPEED px por cuadro: el borde inferior cruza la linea en el tiempo real de inicio.
    true_start, true_end = 1.0, 1.8
    frames = []
    for index in range(75):
        time = index / FPS
        frame = blank_frame()
        bottom = vn.KEYBOARD_LINE_Y - (true_start - time) * FPS * SPEED
        top = vn.KEYBOARD_LINE_Y - (true_end - time) * FPS * SPEED
        if bottom > 8 and top < vn.KEYBOARD_LINE_Y:
            draw_bar(frame, 64, max(top, 8), min(bottom, 484))
        frames.append(frame)
    observations = vn.scan_frames(frames, 0)
    notes, _ = vn.build_notes(observations, FPS, 3.0, layout=LAYOUT)
    assert len(notes) == 1 and notes[0]["pitch"] == 64
    assert notes[0]["start"] == pytest.approx(true_start, abs=0.04)


def test_narrow_run_between_black_and_white_key_is_ambiguous_by_default():
    black_left, black_right = LAYOUT.key_extents()[70]
    # Borde superior de una barra negra con la esquina izquierda mas oscura: 5 px mas angosto.
    assert vn.locate_keys(LAYOUT, black_left + 5, black_right + 1) == ()


def test_narrow_run_resolves_to_black_key_when_it_clearly_fits_best():
    black_left, black_right = LAYOUT.key_extents()[70]
    found = vn.locate_keys(LAYOUT, black_left + 5, black_right + 1, resolve_ambiguity=True)
    assert found == (70,)


def test_top_edge_of_narrow_black_bar_is_assigned_but_bottom_edge_is_not():
    black_left, black_right = LAYOUT.key_extents()[70]
    columns = [np.array([value], dtype=np.float32) for value in (0.0, 100.0, black_left + 5, black_right + 1)]
    for kind, expected in ((vn.TOP_EDGE, 70), (vn.BOTTOM_EDGE, None)):
        observations = vn.EdgeObservations(*columns, np.array([kind], dtype=np.float32))
        edges = vn.assign_keys(observations, LAYOUT)
        assert (list(edges.pitch) == [expected]) if expected else len(edges.pitch) == 0
