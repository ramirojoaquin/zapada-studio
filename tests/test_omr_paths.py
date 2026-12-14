"""Tests of the output paths and the MIDI to notes.json conversion of pdf2midi."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.paths import resolve_omr_outputs


def test_transcription_folder_uses_the_contract_layout(tmp_path):
    (tmp_path / "work.json").write_text("{}")
    outputs = resolve_omr_outputs(tmp_path)
    assert outputs.musicxml == tmp_path / "score" / "omr.musicxml"
    assert outputs.midi == tmp_path / "midi" / "omr.mid"
    assert outputs.notes == tmp_path / "midi" / "omr.notes.json"


def test_plain_folder_gets_flat_files(tmp_path):
    outputs = resolve_omr_outputs(tmp_path)
    assert outputs.musicxml == tmp_path / "omr.musicxml"
    assert outputs.midi == tmp_path / "omr.mid"
