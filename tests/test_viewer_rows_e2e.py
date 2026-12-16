"""The rows of the full drum kit and of the percussion set, with real clicks on a band work with its mix: each row's
label carries its instrument's drawing left of its name; dragging a name moves its row and the order comes back on
reopening (view.json); M and S of each row are the same mixer state as the Tracks panel, both ways (the M of a
percussion instrument whose sound is inside the drums recording stays locked, as there). A single instrument of the
set shows its drawing on the left, lit when it sounds.

Without a GPU (offscreen) the QRhi widgets do not paint: what a viewer shows is checked by drawing its scene
(`scene_image`)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from test_mix_ui_e2e import click, open_tracks_panel
from test_multitrack_e2e import (  # noqa: F401
    PERCUSSION_PITCHES,
    band_work,
    english,
    open_band_work,
    open_percussion_work,
    percussion_work,
    window,
)
from test_song_viewers_e2e import choose_part, scene_image
from test_stage_e2e import open_lane_part
from test_track_rename_e2e import double_click, type_in

from zapada.app.viewers.percussion.percussion_viewer import STROKES_MODE
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import track_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
KIT_NOTES = [{"pitch": pitch, "start": start, "end": start + 0.1, "velocity": 100, "hand": None}
             for pitch, start in ((36, 1.0), (38, 1.5), (42, 2.0), (49, 2.5))]


def drag_row(headers, row: str, target_row: str) -> None:
    """Drags the name of `row` onto the upper edge of `target_row`, as a person does."""
    rows = {each.id: each for each in headers.rows}
    top = headers.geometry().top()
    start = QPoint(20, round(rows[row].rect.center().y() - top))
    end = QPoint(20, round(rows[target_row].rect.top() + 2 - top))
    QTest.mousePress(headers, LEFT, NO_MODIFIER, start)
    QTest.mouseMove(headers, QPoint(start.x(), (start.y() + end.y()) // 2))
    QTest.mouseMove(headers, end)
    QTest.mouseRelease(headers, LEFT, NO_MODIFIER, end)


def saved_order(root, viewer: str) -> list[str]:
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options.get(viewer, {}).get("row_order", [])


def mixer_flags(window, track: str) -> tuple[bool, bool]:
    settings = window.work_view.mix.player.mix_state().settings(track)
    return settings.is_muted, settings.is_soloed


def wait_for(qtbot, condition) -> None:
    qtbot.waitUntil(condition, timeout=15000)


def test_the_drum_kit_rows_move_by_dragging_and_their_m_and_s_follow_the_mixer(qtbot, window, band_work):
    write_notes_file(track_notes_file(WorkPaths(band_work), "drums"), "track-drums", KIT_NOTES, [])
    open_band_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    drums = stage.drums
    wait_for(qtbot, lambda: stage.shown_viewers() == ("drum-kit",) and len(drums.hits) == len(KIT_NOTES))
    headers = drums.row_headers
    # Each lane of the split kit has the track of its piece and its M and S, right of the name.
    assert drums.row_tracks["snare"] == "snare" and drums.row_tracks["hihat"] == "hi_hat"
    wait_for(qtbot, lambda: headers.isVisible() and headers.mute_button("snare").isEnabled())
    assert headers.geometry().left() == round(drums.kit_width())
    # The drawing of each piece is left of its name: the label column is not empty where it goes.
    image = scene_image(drums)
    snare = drums.lane_rect("snare")
    icon_x = round(drums.kit_width() + 8 + 11)
    assert image.pixelColor(icon_x, round(snare.center().y())) != image.pixelColor(icon_x, round(snare.top() + 1))
    # M of the snare row mutes the snare in the mixer and the Tracks panel shows it.
    click(headers.mute_button("snare"))
    wait_for(qtbot, lambda: mixer_flags(window, "snare") == (True, False))
    open_tracks_panel(window)
    panel = window.work_view.mix.panel
    wait_for(qtbot, lambda: "snare" in panel.rows and panel.rows["snare"].mute_button.isChecked())
    # S of the kick in the Tracks panel (the drums row opened) shows on the kick row of the viewer, and its S there
    # takes it off.
    if not panel.rows["drums"].is_expanded():
        click(panel.rows["drums"].expand_button)
    click(panel.rows["kick"].solo_button)
    wait_for(qtbot, lambda: headers.solo_button("kick").isChecked())
    click(headers.solo_button("kick"))
    wait_for(qtbot, lambda: mixer_flags(window, "kick") == (False, False))
    assert not panel.rows["kick"].solo_button.isChecked()
    # A track renamed in the Tracks panel takes its new name on its row.
    double_click(panel.rows["snare"].name_label)
    editor = panel.rows["snare"].name_editor
    type_in(qtbot, editor, "Second snare")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait_for(qtbot, lambda: drums.row_names.get("snare") == "Second snare")
    assert drums.row_label("snare") == "Second snare"
    # Dragging the kick (the bottom lane) onto the top one puts it first; the order is saved and comes back.
    assert drums.shown_lanes()[-1] == "kick"
    drag_row(headers, "kick", drums.shown_lanes()[0])
    assert drums.shown_lanes()[0] == "kick"
    assert saved_order(band_work, "drum-kit")[0] == "kick"
    window.work_view.close_work()
    open_band_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "drums")
    wait_for(qtbot, lambda: len(stage.drums.hits) == len(KIT_NOTES))
    assert stage.drums.shown_lanes()[0] == "kick"


def test_the_percussion_rows_move_and_solo_and_a_single_instrument_shows_its_drawing(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    percussion = stage.percussion
    wait_for(qtbot, lambda: stage.shown_viewers() == ("percussion",) and len(percussion.hits) > 0)
    headers = percussion.row_headers
    assert percussion.row_tracks["congas"] == "drums/congas"
    wait_for(qtbot, lambda: headers.isVisible() and headers.solo_button("drums/cowbell").isEnabled())
    # The sound of each instrument is inside the drums recording: its M is locked and its S plays it as MIDI.
    assert not headers.mute_button("drums/cowbell").isEnabled()
    assert "Its sound is inside" in headers.mute_button("drums/cowbell").toolTip()
    click(headers.solo_button("drums/cowbell"))
    wait_for(qtbot, lambda: mixer_flags(window, "drums/cowbell")[1])
    wait_for(qtbot, lambda: headers.mute_button("drums/cowbell").isEnabled())
    open_tracks_panel(window)
    panel = window.work_view.mix.panel
    wait_for(qtbot, lambda: "drums/cowbell" in panel.rows and panel.rows["drums/cowbell"].solo_button.isChecked())
    if not panel.rows["drums"].is_expanded():
        click(panel.rows["drums"].expand_button)
    click(panel.rows["drums/cowbell"].solo_button)
    wait_for(qtbot, lambda: not headers.solo_button("drums/cowbell").isChecked())
    # The last row dragged onto the first one goes first and is saved.
    rows = percussion.ordered_lane_ids()
    drag_row(headers, rows[-1], rows[0])
    assert percussion.ordered_lane_ids()[0] == rows[-1]
    assert saved_order(percussion_work, "percussion")[0] == rows[-1]
    assert percussion.lane_rect(rows[-1]).top() < percussion.lane_rect(rows[0]).top()
    # A single instrument of the set: its strokes, with the conga drawn on the left and lit when it sounds.
    choose_part(qtbot, window, "percussion", "drums/congas")
    wait_for(qtbot, lambda: percussion.hits.mode == STROKES_MODE and len(percussion.hits) > 0)
    assert percussion.set_panel_width() > 0 and set(percussion.set_instrument_rects()) == {"congas"}
    first = float(percussion.hits.starts[0])
    assert percussion.lane_levels_at(first + 0.02).get("congas", 0.0) > 0.2
    assert percussion.lane_levels_at(first - 0.05).get("congas", 0.0) == 0.0
