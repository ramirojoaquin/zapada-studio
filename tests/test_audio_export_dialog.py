"""Export audio dialog: the default name and the request it builds."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from zapada.app.dialogs.audio_export_dialog import AudioExportContext, AudioExportDialog, default_name
from zapada.audio.track_tree import TrackNode

APP = QApplication.instance() or QApplication([])


def make_context(tmp_path, **changes) -> AudioExportContext:
    values = {"work_root": tmp_path, "title": "My song / live", "tracks": (TrackNode("bass"), TrackNode("vocals")),
              "loop": (1.0, 3.0),
              "speed_percent": 80, "transpose": -2, "is_coupled": False, "gains": {"bass": 1.0},
              "output_folder": tmp_path / "audio"}
    values.update(changes)
    values["tracks"] = tuple(TrackNode(track) if isinstance(track, str) else track for track in values["tracks"])
    return AudioExportContext(**values)


def test_the_default_name_is_free_and_safe(tmp_path):
    assert default_name("My song / live", tmp_path) == "My song   live"
    (tmp_path / "My song   live.wav").write_bytes(b"")
    assert default_name("My song / live", tmp_path) == "My song   live (2)"
    assert default_name("///", tmp_path) == "zapada"


def test_the_request_carries_the_choices_and_the_view_state(tmp_path):
    dialog = AudioExportDialog(make_context(tmp_path))
    dialog.format.choose("mp3")
    dialog.range.choose("loop")
    dialog.track_checks["vocals"].setChecked(True)
    request = dialog.request()
    assert (request.audio_format, request.tracks, request.is_mix) == ("mp3", ("vocals",), True)
    assert (request.start_seconds, request.end_seconds, request.speed, request.pitch_semitones) == (1.0, 3.0, 0.8, -2)
    assert request.output_dir == tmp_path / "audio" and request.name == "My song   live"
    assert request.is_original_audio is False and request.gains == {"bass": 1.0}


def test_the_original_mix_asks_for_the_original_audio(tmp_path):
    dialog = AudioExportDialog(make_context(tmp_path, gains=None, loop=None))
    request = dialog.request()
    assert request.is_original_audio and request.gains is None and request.start_seconds is None


@pytest.mark.parametrize("folder", ["", "relative"])
def test_a_bad_folder_blocks_the_export(tmp_path, folder):
    dialog = AudioExportDialog(make_context(tmp_path))
    dialog.folder_edit.setText(folder)
    assert dialog.problem() and not dialog.export_button.isEnabled()


def test_safe_file_stem_replaces_separators_and_falls_back():
    from zapada.app.dialogs.export_common import safe_file_stem

    assert safe_file_stem("a/b\\c") == "a b c"
    assert safe_file_stem(" .. ") == "zapada"
    assert safe_file_stem("", "chords") == "chords"
