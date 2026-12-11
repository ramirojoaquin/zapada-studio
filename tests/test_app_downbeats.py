"""Bars marked by hand (downbeats): store, shortcuts, timeline and closing the player."""
import json
import logging

import pytest
from PySide6.QtWidgets import QMessageBox

from zapada.app.i18n import install_language
from zapada.app.player.timeline import TimelineWidget
from zapada.app.shortcuts import SHORTCUTS
from zapada.app.work.markers_store import MarkersDocument
from zapada.app.work.panels import MarkersPanel
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.markers import read_markers_file


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    """The preferences (QSettings) go to a temporary folder, never to ~/.config."""
    from PySide6.QtCore import QSettings
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


@pytest.fixture
def spanish(qapp):
    """The interface in Spanish (the app starts in English); restored at the end."""
    assert install_language("es")
    yield
    install_language("en")


def test_adding_sorts_and_saves(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    document = MarkersDocument(path)
    document.add_downbeat(12.48)
    document.add_downbeat(3.0)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert [d["time"] for d in content["downbeats"]] == [3.0, 12.48]
    assert all(d["id"].startswith("d-") for d in content["downbeats"])


def test_undo_removes_the_last_tapped_not_the_latest(qtbot, tmp_path):
    document = MarkersDocument(tmp_path / "markers.json")
    document.add_downbeat(30.0)
    second = document.add_downbeat(10.0)
    assert document.undo_downbeat() == second
    assert [d.time for d in document.data.downbeats] == [30.0]
    document.undo_downbeat()
    assert document.undo_downbeat() is None


def test_clear_all(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    document = MarkersDocument(path)
    document.add_downbeat(1.0)
    document.add_downbeat(2.0)
    document.clear_downbeats()
    assert read_markers_file(path).downbeats == []


def test_keeps_markers_and_loops(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    document = MarkersDocument(path)
    document.add_marker(5.0, "A")
    document.add_loop(1.0, 2.0, "L")
    document.add_downbeat(4.0)
    document.undo_downbeat()
    read_back = read_markers_file(path)
    assert [m.label for m in read_back.markers] == ["A"] and [l.label for l in read_back.loops] == ["L"]
    assert not list(tmp_path.glob("*.tmp"))


def test_an_old_file_without_the_field_is_valid(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    path.write_text(json.dumps({"version": 1, "markers": [{"id": "m-1", "time": 2.0}], "loops": []}))
    document = MarkersDocument(path)
    assert document.data.downbeats == [] and len(document.data.markers) == 1
    document.add_downbeat(1.5)
    assert len(read_markers_file(path).downbeats) == 1


def test_reads_unsorted_downbeats_and_sorts_them(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    path.write_text(json.dumps({"version": 1, "markers": [], "loops": [],
                                "downbeats": [{"id": "d-2", "time": 9.0}, {"id": "d-1", "time": 1.0}]}))
    assert [d.time for d in read_markers_file(path).downbeats] == [1.0, 9.0]


def test_the_panel_counts_and_asks_for_confirmation(qtbot, tmp_path, monkeypatch, spanish):
    document = MarkersDocument(tmp_path / "markers.json")
    panel = MarkersPanel()
    qtbot.addWidget(panel)
    panel.set_document(document)
    assert panel.downbeat_label.text() == "0 compases marcados"
    document.add_downbeat(1.0)
    assert panel.downbeat_label.text() == "1 compás marcado"
    document.add_downbeat(2.0)
    assert panel.downbeat_label.text() == "2 compases marcados"
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    panel.clear_downbeats()
    assert len(document.data.downbeats) == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    panel.clear_downbeats()
    assert document.data.downbeats == []


def test_the_timeline_draws_the_bars(qtbot, tmp_path):
    document = MarkersDocument(tmp_path / "markers.json")
    document.add_downbeat(10.0)
    work_clock = PlaybackClock()
    work_clock.duration = 100.0
    line = TimelineWidget(work_clock)
    qtbot.addWidget(line)
    line.resize(400, 64)
    line.set_markers(document.data)
    assert [d.time for d in line.markers.downbeats] == [10.0]
    picture = line.grab().toImage()
    assert picture.width() == round(400 * picture.devicePixelRatio())


def test_the_bar_shortcuts_are_in_the_table():
    key_events = {spec.action_id: spec.keys for spec in SHORTCUTS}
    assert key_events["add_downbeat"] == ("B",) and key_events["undo_downbeat"] == ("Shift+B",)


def test_shortcut_b_adds_a_bar_in_the_window(qtbot, tmp_path, monkeypatch):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    view = WorkView(JobQueue())
    qtbot.addWidget(view)
    view.markers = MarkersDocument(tmp_path / "markers.json", view)
    view.markers.changed.connect(view._on_markers_changed)
    view.markers_panel.set_document(view.markers)
    view.controller.clock.duration = 100.0
    view.controller.clock.jump(12.5)
    view.callbacks()["add_downbeat"]()
    assert [d.time for d in view.timeline.markers.downbeats] == [12.5]
    view.callbacks()["undo_downbeat"]()
    assert view.timeline.markers.downbeats == []
    view.controller.shutdown()


def test_closing_twice_does_not_pause_a_terminated_mpv(qtbot, caplog):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    view = WorkView(JobQueue())
    qtbot.addWidget(view)
    with caplog.at_level(logging.ERROR):
        view.shutdown()
        view.shutdown()
        view.controller.pause()
    assert view.controller.is_terminated
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
