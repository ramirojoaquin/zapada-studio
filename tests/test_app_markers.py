"""Saving markers: atomic write, contract of markers.json and reload on external changes."""
import json
import os
import time

import pytest

from zapada.app.work.markers_store import MarkersDocument
from zapada.files import replace_file
from zapada.works.markers import MarkersError, read_markers_file


def test_saving_follows_the_contract(qtbot, tmp_path):
    path = tmp_path / "Transcription" / "markers.json"
    document = MarkersDocument(path)
    document.add_marker(12.48, "Tema A")
    document.add_marker(3.0)
    document.add_loop(12.48, 31.2, "Intro")
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["version"] == 1 and content["updated"]
    assert [m["time"] for m in content["markers"]] == [3.0, 12.48]
    assert content["loops"][0] == {**content["loops"][0], "start": 12.48, "end": 31.2, "label": "Intro"}
    assert not list(path.parent.glob("*.tmp"))


def test_reloads_when_another_process_rewrites_by_rename(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    document = MarkersDocument(path)
    document.add_marker(1.0, "propio")
    changes_seen = []
    document.changed.connect(lambda: changes_seen.append(1))
    external_data = {"version": 1, "updated": "2026-11-26T02:10:00.123-03:00",
               "markers": [{"id": "m-1", "time": 9.5, "label": "externo"}], "loops": []}
    temporary = tmp_path / "markers.json.ext"
    temporary.write_text(json.dumps(external_data), encoding="utf-8")
    # A later date than the own write, so the change shows even where the clock of the disk is coarse.
    own_change = path.stat().st_mtime_ns
    os.utime(temporary, ns=(own_change + 1_000_000_000, own_change + 1_000_000_000))
    # Renamed as the app's writers do (zapada.files), which waits while Windows still holds the file a moment.
    replace_file(temporary, path)
    qtbot.waitUntil(lambda: document.data.markers and document.data.markers[0].label == "externo", timeout=4000)
    assert changes_seen
    document.add_marker(20.0, "despues")
    assert [m.label for m in read_markers_file(path).markers] == ["externo", "despues"]


def test_an_own_write_does_not_trigger_a_reload(qtbot, tmp_path):
    document = MarkersDocument(tmp_path / "markers.json")
    document.add_marker(1.0)
    assert document.reload_if_modified() is False


def test_an_unknown_version_is_reported(qtbot, tmp_path):
    path = tmp_path / "markers.json"
    path.write_text(json.dumps({"version": 9}))
    with pytest.raises(MarkersError):
        read_markers_file(path)
    document = MarkersDocument(path)
    errors = []
    document.error_occurred.connect(errors.append)
    path.write_text(json.dumps({"version": 7}))
    os.utime(path, (time.time() + 5, time.time() + 5))
    document.reload_if_modified()
    assert errors


def test_navigation_between_markers(qtbot, tmp_path):
    document = MarkersDocument(tmp_path / "markers.json")
    for seconds in (5.0, 10.0, 20.0):
        document.add_marker(seconds)
    assert document.previous_marker_time(10.0) == 5.0
    assert document.next_marker_time(10.0) == 20.0
    assert document.next_marker_time(20.0) is None


@pytest.mark.parametrize("content", ["[]", "3", json.dumps({"version": 1, "markers": [3]})])
def test_a_markers_file_of_the_wrong_shape_is_markers_unreadable(tmp_path, content):
    path = tmp_path / "markers.json"
    path.write_text(content)
    with pytest.raises(MarkersError) as caught:
        read_markers_file(path)
    assert caught.value.info.code == "markers-unreadable"
