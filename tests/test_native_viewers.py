"""each instrument of the catalog opens a viewer of its family without error. For each profile its native viewer
is built
(`viewer_catalog.native_viewer`) off screen with the export constructor (`video_frames`) and a part
of that profile with notes, and 1 frame is drawn: the drums with their hits, the voices with their curve and their
lyrics, and the rest
with a bass line."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication
from video_work import make_video_work

from zapada.app.export.video_export import ExportRequest, build_plan
from zapada.app.viewers.video_frames import OFFSCREEN_VIEWERS, WorkNotes, image_bytes
from zapada.app.viewers.viewer_catalog import is_pitched_instrument, native_viewer, viewer_block_reason
from zapada.app.viewers.viewer_engine import render_frame
from zapada.instruments.catalog import load_catalog

WIDTH, HEIGHT = 640, 360


@pytest.fixture(scope="module", autouse=True)
def application():
    # QApplication: the off-screen staff is a widgets view.
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def notes(tmp_path_factory):
    root = tmp_path_factory.mktemp("vis24")
    work = make_video_work(root / "work", 3.0, with_song=True)
    plan = build_plan(ExportRequest(work.root, root / "videos" / "work.mp4", viewers=[("piano", "")])).frames
    return WorkNotes(replace(plan, width=WIDTH, height=HEIGHT))


def source_track(instrument) -> str:
    """The track of the test work whose notes the profile reads: hits, voice or a line with pitch."""
    if not is_pitched_instrument(instrument.id):
        return "drums"
    return "vocals" if instrument.family == "voice" else "bass"


def test_each_catalog_instrument_opens_its_native_viewer_and_draws_a_frame(notes):
    instruments = load_catalog().instruments
    drawn = {}
    for instrument in instruments:
        viewer = native_viewer(instrument.id)
        assert not viewer_block_reason(viewer, instrument.id), instrument.id
        part = replace(notes.part(source_track(instrument)), instrument=instrument.id)
        image = render_frame(OFFSCREEN_VIEWERS[viewer](notes, part), WIDTH, HEIGHT, 1.0)
        pixels = image_bytes(image).reshape(HEIGHT, WIDTH, 4)
        assert not (pixels == pixels[0, 0]).all(axis=2).all(), instrument.id
        drawn[instrument.id] = viewer
    assert len(drawn) == len(instruments) == 84
    # The drums in their viewer, the voices and the choir in the voice one, the mallets on the keyboard and the other
    # unpitched
    # percussion in the roll (its notes are not the pieces of the kit).
    assert drawn["drum-kit"] == "drum-kit" and drawn["percussion"] == "percussion"
    assert {drawn[name] for name in ("soprano", "tenor", "bass", "choir")} == {"voice"}
    assert {drawn[name] for name in ("marimba", "xylophone", "vibraphone", "glockenspiel", "timpani")} == {"piano"}
    assert {drawn[name] for name in ("congas", "cajon", "bombo-leguero")} == {"roll"}
