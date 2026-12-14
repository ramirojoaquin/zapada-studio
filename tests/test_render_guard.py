"""An error while drawing a viewer is logged once, leaves the viewer in an error state and does not repeat on every
frame; new data for the viewer clears it."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QLabel

from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.drums.drum_viewer import DrumHits, DrumWidget
from zapada.app.viewers.piano.keyboard import KeyboardWidget
from zapada.app.viewers.piano.piano_roll import PianoRollWidget
from zapada.app.viewers.strings.string_layout import GUITAR_KIND
from zapada.app.viewers.strings.string_viewer import StringScene, StringSceneError, StringViewerWidget
from zapada.app.viewers.strings.tablature import TablatureWidget
from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_viewer import VoiceNotes, VoiceWidget
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.catalog import load_catalog
from zapada.instruments.string_notes import build_fretted_notes
from zapada.instruments.tablature import TabNotes, instrument_neck

CATALOG = load_catalog()


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def guitar_scene(instrument_id: str = "guitar") -> StringScene:
    instrument = CATALOG.get(instrument_id)
    neck = instrument_neck(instrument)
    starts = np.array([0.0, 0.5, 1.0])
    notes = build_fretted_notes(starts, starts + 0.4, np.array([40, 64, 45]), instrument, 0, neck)
    return StringScene(notes, neck.tuning, 0, neck.frets, False)


def mismatched_scene() -> StringScene:
    """Notes of the 6 string guitar on the tuning of a 4 string bass."""
    scene = guitar_scene()
    scene.tuning = instrument_neck(CATALOG.get("bass-4-string")).tuning
    assert int(scene.notes.strings.max()) >= len(scene.tuning)
    return scene


@pytest.fixture
def viewer():
    widget = StringViewerWidget(PlaybackClock(10.0), GUITAR_KIND)
    widget.resize(900, 400)
    return widget


def shown_error(widget) -> bool:
    """Whether the viewer shows its drawing error notice."""
    return any(label.isVisible() for label in widget.findChildren(QLabel))


def test_a_consistent_scene_draws(viewer, caplog):
    viewer.set_string_scene(guitar_scene())
    assert viewer.paint_guarded(QuadBatch())
    assert viewer._render_error == ""
    assert not caplog.records


def test_without_a_tuning_the_viewer_does_not_fail(viewer):
    assert viewer.paint_guarded(QuadBatch())
    assert viewer._render_error == ""


def test_notes_outside_the_tuning_are_a_data_error(viewer):
    viewer.set_string_scene(mismatched_scene())
    with pytest.raises(StringSceneError, match="string 5"):
        viewer.paint_scene(QuadBatch(), viewer.renderer)


def test_a_drawing_error_is_logged_once_and_the_viewer_stays_in_error(viewer, caplog):
    viewer.set_string_scene(mismatched_scene())
    with caplog.at_level(logging.ERROR):
        results = [viewer.paint_guarded(QuadBatch()) for _ in range(30)]
    assert results == [False] * 30
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "StringViewerWidget" in errors[0].getMessage()
    assert "tuning (28, 33, 38, 43)" in errors[0].getMessage()
    assert "string 5" in viewer._render_error


def test_the_viewer_notice_shows_and_goes_away_when_the_data_changes(viewer, qtbot):
    qtbot.addWidget(viewer)
    viewer.show()
    viewer.set_string_scene(mismatched_scene())
    assert not viewer.paint_guarded(QuadBatch())
    qtbot.waitUntil(lambda: shown_error(viewer))
    viewer.set_string_scene(guitar_scene())
    assert viewer._render_error == ""
    assert not shown_error(viewer)
    assert viewer.paint_guarded(QuadBatch())


def test_without_a_tuning_the_viewer_draws_what_is_missing(viewer):
    batch = QuadBatch()
    assert viewer.paint_guarded(batch)
    assert viewer._render_error == ""
    assert len(batch) > 0


def failing_paint(batch, renderer):
    raise ValueError("bad data")


def tablature_with_new_data(clock):
    widget = TablatureWidget(clock)
    return widget, lambda: widget.set_tab(TabNotes(), (40, 45, 50, 55, 59, 64))


def drums_with_new_data(clock):
    widget = DrumWidget(clock)
    return widget, lambda: widget.set_hits(DrumHits())


def voice_with_new_data(clock):
    widget = VoiceWidget(clock)
    return widget, lambda: widget.set_voice(VoiceNotes(), None)


def roll_with_new_data(clock):
    widget = PianoRollWidget(clock)
    return widget, lambda: widget.set_layers([])


def karaoke_with_new_data(clock):
    widget = KaraokeWidget(clock)
    return widget, lambda: widget.set_lines([])


def keyboard_with_new_data(clock):
    widget = KeyboardWidget(clock)
    return widget, lambda: widget.set_notes(None)


@pytest.mark.parametrize("build", [tablature_with_new_data, drums_with_new_data, voice_with_new_data,
                                   roll_with_new_data, karaoke_with_new_data, keyboard_with_new_data])
def test_a_viewer_in_error_draws_again_when_its_part_changes(build, qtbot, monkeypatch):
    widget, give_new_data = build(PlaybackClock(10.0))
    qtbot.addWidget(widget)
    widget.resize(600, 300)
    widget.show()
    monkeypatch.setattr(widget, "paint_scene", failing_paint)
    assert not widget.paint_guarded(QuadBatch())
    qtbot.waitUntil(lambda: shown_error(widget))
    monkeypatch.undo()
    give_new_data()
    assert widget._render_error == ""
    assert not shown_error(widget)
    assert widget.paint_guarded(QuadBatch())


def test_a_pipeline_that_cannot_be_created_leaves_the_viewer_in_error_once(qtbot, monkeypatch, caplog):
    widget, give_new_data = tablature_with_new_data(PlaybackClock(10.0))
    qtbot.addWidget(widget)

    def missing_shader(rhi, pass_descriptor):
        raise OSError("quad.vert.qsb is missing")

    monkeypatch.setattr(widget.renderer, "ensure", missing_shader)
    monkeypatch.setattr(widget, "rhi", lambda: None)
    monkeypatch.setattr(widget, "renderTarget", lambda: SimpleNamespace(renderPassDescriptor=lambda: None))
    with caplog.at_level(logging.ERROR):
        widget.initialize(None)
        widget.initialize(None)
    assert len([record for record in caplog.records if record.levelno >= logging.ERROR]) == 1
    assert "quad.vert.qsb" in widget._render_error
    give_new_data()
    assert "quad.vert.qsb" in widget._render_error
    assert not widget.renderer.is_ready
