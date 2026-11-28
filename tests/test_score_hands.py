"""El borrador de partitura respeta las manos corregidas a mano en la app (`<fuente>.hands.json`)."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))
pytest.importorskip("music21")

from omr_tools.score_cli import assign_hands  # noqa: E402
from piano_lab import pipeline  # noqa: E402
from piano_lab.hand_overrides import HandOverride, HandOverrideSet  # noqa: E402
from piano_lab.media import MediaKind  # noqa: E402
from piano_lab.notes_io import hands_file_for, write_hand_overrides  # noqa: E402
from piano_lab.work import WorkPaths  # noqa: E402


def make_notes() -> list[dict]:
    return [{"pitch": 40, "start": 0.0, "end": 0.5, "velocity": 80},
            {"pitch": 84, "start": 0.0, "end": 0.5, "velocity": 80},
            {"pitch": 64, "start": 1.0, "end": 1.5, "velocity": 80}]


def test_assign_hands_applies_saved_corrections(tmp_path: Path):
    notes_path = tmp_path / "audio.notes.json"
    write_hand_overrides(hands_file_for(notes_path), HandOverrideSet([HandOverride(64, 1.0, "L")]))
    assigned = assign_hands(notes_path, make_notes())
    assert [note["hand"] for note in assigned if note["pitch"] == 64] == ["L"]


def test_assign_hands_without_corrections_splits_by_register(tmp_path: Path):
    assigned = assign_hands(tmp_path / "audio.notes.json", make_notes())
    hands = {note["pitch"]: note["hand"] for note in assigned}
    assert hands[40] == "L" and hands[84] == "R"


def test_score_is_outdated_when_hand_corrections_change(tmp_path: Path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.score_dir.mkdir(parents=True)
    paths.notes_file("audio").write_text(json.dumps({"notes": make_notes()}))
    for suffix in ("musicxml", "pdf", "tempo.json"):
        (paths.score_dir / f"audio.{suffix}").write_text("x")
    old = paths.notes_file("audio").stat().st_mtime - 100
    for path in (paths.notes_file("audio"), *paths.score_dir.iterdir()):
        os.utime(path, (old, old))
    assert pipeline.derive_stage_state(paths, "score", MediaKind.VIDEO).status == pipeline.StageStatus.DONE
    paths.hands_file("audio").write_text("{}")
    state = pipeline.derive_stage_state(paths, "score", MediaKind.VIDEO)
    assert state.status == pipeline.StageStatus.OUTDATED
    assert state.newer_input == paths.hands_file("audio")
