"""The viewers of the video export draw the groups of the track tree and their leaves as the stage does: the voices with
the lead and the backing as two lines, the percussion set with a drawing per instrument, a kit piece by strokes and a
family in the roll with a layer per child."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from test_track_group_viewers_e2e import BACKING_NOTES, LEAD_NOTES, SET_NOTES, make_groups_work

from zapada.app.export.video_export import ExportSlot, FramePlan
from zapada.app.viewers.percussion.percussion_viewer import SET_MODE, STROKES_MODE
from zapada.app.viewers.video_frames import StageFrames


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def frames_of(root: Path, viewer: str, part: str) -> StageFrames:
    plan = FramePlan(work_root=root, width=640, height=360, fps=30, start_seconds=0.0, speed=1.0, frame_count=90,
                     slots=(ExportSlot(viewer, part),))
    return StageFrames(plan)


def test_the_voices_group_exports_the_lead_and_the_backing_as_two_lines(tmp_path):
    root = make_groups_work(tmp_path / "work", "kit")
    voice = frames_of(root, "voice", "vocals").frames[0].scene
    assert len(voice.voice_notes) == len(LEAD_NOTES) + len(BACKING_NOTES)
    assert sorted(set(voice.voice_notes.lines.tolist())) == [1, 2]


def test_the_percussion_set_exports_with_a_drawing_per_instrument_and_a_leaf_by_strokes(tmp_path):
    root = make_groups_work(tmp_path / "work", "set")
    group = frames_of(root, "percussion", "drums").frames[0].scene
    assert group.hits.mode == SET_MODE and len(group.hits) == len(SET_NOTES)
    leaf = frames_of(root, "percussion", "drums/congas").frames[0].scene
    assert leaf.hits.mode == STROKES_MODE and set(leaf.hits.lane_ids) == {"conga-open", "conga-muted"}


def test_a_family_exports_in_the_roll_with_a_layer_per_child(tmp_path):
    root = make_groups_work(tmp_path / "work", "kit")
    roll = frames_of(root, "roll", "other/woodwind").frames[0].scene
    assert [layer.name for layer in roll.layers] == ["Clarinet", "Saxophone"]
