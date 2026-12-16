"""The percussion viewer with real clicks on the whole window: a percussion part opens on its lanes, the viewer menu
switches it to the drums and back, a click on the lanes seeks and the hit at the playhead lights with the glow of what
sounds while the next one of each lane only carries a thin frame; the zoom of its bar changes the window.

Without a GPU (offscreen) the QRhi widgets do not paint: what the viewer shows is checked by drawing its scene with the
same batch it would send to the GPU (`scene_image`)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from test_song_viewers_e2e import bar, choose_part, choose_viewer, click, is_tinted_near, scene_image, window, x_at  # noqa: F401
from test_stage_e2e import make_band_work

from zapada.app.ui import theme
from zapada.app.viewers.drums.drum_viewer import hit_scale
from zapada.app.viewers.percussion.percussion_viewer import GLOW_SPREAD, MIN_HIT_SIZE, NEXT_FRAME_GAP
from zapada.instruments.percussion import piece_for_gm_note
from zapada.transcription.notes_io import write_notes_file

pytestmark = pytest.mark.usefixtures("process_pool")

# Congas (63 open on drum 1, 64 open on drum 2, 62 muted), a cowbell, a shaker and an unnamed sound.
PERCUSSION_NOTES = [{"pitch": pitch, "start": start, "end": start + 0.1, "velocity": velocity, "hand": None}
                    for start, pitch, velocity in ((1.0, 63, 110), (1.5, 64, 90), (2.0, 62, 60), (1.0, 56, 100),
                                                   (2.0, 56, 100), (3.0, 56, 100), (1.25, 70, 70), (1.75, 70, 70),
                                                   (2.5, 96, 100), (3.5, 96, 100))]
LANES = ("shaker", "cowbell", "congas", "percussion-1")
LANE_OF_NOTE = {63: "congas", 64: "congas", 62: "congas", 56: "cowbell", 70: "shaker", 96: "percussion-1"}


def make_percussion_work(root: Path) -> Path:
    """A band work whose drums are percussion: its notes and the percussion sheet chosen in tracks.json."""
    make_band_work(root)
    midi = root / "Transcription" / "midi"
    write_notes_file(midi / "track-drums.notes.json", "track-drums", PERCUSSION_NOTES, [])
    (midi / "tracks.json").write_text(json.dumps({"version": 1, "tracks": {
        "drums": {"source": "track-drums", "instrument": "percussion", "instrument_choice": "user"}}}),
        encoding="utf-8")
    return root


def open_percussion(qtbot, window, tmp_path):
    from test_stage_e2e import open_work_in_part

    open_work_in_part(qtbot, window, make_percussion_work(tmp_path / "work"))
    choose_part(qtbot, window, "piano", "drums")
    stage = window.work_view.stage
    qtbot.waitUntil(lambda: len(stage.percussion.hits) == len(PERCUSSION_NOTES), timeout=15000)
    return stage


def test_a_percussion_part_opens_on_its_lanes_and_switches_to_the_drums_and_back(qtbot, window, tmp_path):
    stage = open_percussion(qtbot, window, tmp_path)
    assert stage.shown_viewers() == ("percussion",)
    assert bar(window, "percussion").viewer_button.text() == "Percussion"
    percussion = stage.percussion
    assert percussion.hits.lane_ids == LANES
    image = scene_image(percussion)
    for note in PERCUSSION_NOTES:
        lane = LANE_OF_NOTE[note["pitch"]]
        x, y = x_at(percussion, note["start"]), round(percussion.lane_rect(lane).center().y())
        if note["start"] > percussion.visible_window()[1]:
            continue
        if note["pitch"] == 62:  # the muted conga is hollow: color on its edge, background in its center
            assert not is_tinted_near(image, x, y) and is_tinted_near(image, x - 9, y)
        else:
            assert is_tinted_near(image, x, y), note
    choose_viewer(qtbot, window, "percussion", "drum-kit")
    assert stage.shown_viewers() == ("drum-kit",)
    outside_kit = sum(piece_for_gm_note(note["pitch"]) is None for note in PERCUSSION_NOTES)
    qtbot.waitUntil(lambda: stage.drums.hits.unknown == outside_kit, timeout=15000)
    notice = stage.panes["drum-kit"].bar.notice_label
    qtbot.waitUntil(lambda: "Percussion viewer" in notice.text(), timeout=5000)
    assert notice.text().startswith(str(outside_kit))
    choose_viewer(qtbot, window, "drum-kit", "percussion")
    assert stage.shown_viewers() == ("percussion",)


def test_a_click_seeks_and_lights_the_hit_that_sounds_not_the_next_one(qtbot, window, tmp_path):
    stage = open_percussion(qtbot, window, tmp_path)
    percussion = stage.percussion
    clock = percussion.clock
    target = 2.02  # just after the hits at 2 s: a click lands within half a pixel, never before them
    y = round(percussion.lane_rect("congas").center().y())
    QTest.mouseClick(percussion, Qt.MouseButton.LeftButton, pos=QPoint(x_at(percussion, target), y))
    qtbot.waitUntil(lambda: abs(clock.now() - target) < 0.05, timeout=5000)
    struck = percussion.struck_lanes(clock.now() + 0.01)
    assert {"congas", "cowbell"} <= struck
    coming = {percussion.hits.lane_ids[int(percussion.hits.lanes[position])]: float(percussion.hits.starts[position])
              for position in percussion.next_hits(clock.now() + 0.01)}
    assert coming == {"cowbell": pytest.approx(3.0), "percussion-1": pytest.approx(2.5)}
    image = scene_image(percussion)
    assert image.pixelColor(x_at(percussion, 2.0), y) != theme.BACKGROUND
    cowbell_y = round(percussion.lane_rect("cowbell").center().y())
    half = max(MIN_HIT_SIZE, percussion._hit_size() * float(hit_scale(np.array([100]))[0])) / 2
    glow = theme.NOTE_GLOW.lightness()
    # Just outside the cowbell hit that sounds (2 s): its glow. Just outside the next one (3 s), between the hit and its
    # frame: no glow, the next hit does not look as if it sounded.
    assert image.pixelColor(x_at(percussion, 2.0) + round(half + GLOW_SPREAD / 2), cowbell_y).lightness() > glow - 40
    gap = [image.pixelColor(x_at(percussion, 3.0) + round(half + offset), cowbell_y).lightness()
           for offset in np.arange(0.5, NEXT_FRAME_GAP + 1.5, 0.5)]
    assert max(gap) < glow - 40
    assert is_tinted_near(image, x_at(percussion, 3.0) + round(half + NEXT_FRAME_GAP + 1), cowbell_y)


def test_the_zoom_of_its_bar_changes_the_window(qtbot, window, tmp_path):
    stage = open_percussion(qtbot, window, tmp_path)
    before = stage.percussion.window_seconds
    click(stage.percussion_options.zoom_in_button)
    assert stage.percussion.window_seconds < before
    click(stage.percussion_options.zoom_out_button)
    assert stage.percussion.window_seconds == pytest.approx(before)


def test_a_lane_name_longer_than_the_label_column_is_cut_and_a_short_one_kept(qtbot):
    from PySide6.QtGui import QFont, QFontMetricsF

    from zapada.app.viewers.percussion.percussion_viewer import PercussionWidget
    from zapada.audio.playback_clock import PlaybackClock
    from zapada.instruments.percussion_sounds import PercussionLane, lane_of_note

    widget = PercussionWidget(PlaybackClock(duration=10.0))
    qtbot.addWidget(widget)
    font = QFont()
    font.setPixelSize(12)
    long_label = widget.lane_label(PercussionLane("long", "Cowbell, agogo, wood block or claves, all alike", ""))
    assert long_label.endswith("…")
    assert QFontMetricsF(font).horizontalAdvance(long_label) <= widget.label_column_width - 2 * theme.SPACE_3
    for note in (108, 109, 110, 111, 112):  # every family name fits whole in English
        assert widget.lane_label(lane_of_note(note)) == lane_of_note(note).name


def test_a_part_with_pitches_in_the_drums_viewer_has_no_percussion_notice(qtbot, window, tmp_path):
    """The piano's notes fall on no drum piece, but they are not percussion beside a kit: no notice."""
    from test_stage_e2e import make_band_work, open_work_in_part

    open_work_in_part(qtbot, window, make_band_work(tmp_path / "band"))
    stage = window.work_view.stage
    window.work_view.stage_slots.show_viewer("drum-kit")
    qtbot.waitUntil(lambda: stage.drums.hits.unknown > 0, timeout=15000)
    assert stage.panes["drum-kit"].bar.notice_label.text() == ""
