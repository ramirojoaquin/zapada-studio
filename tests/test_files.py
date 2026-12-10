"""Atomic writes and inter-process locks shared by every writer of a work folder (zapada.files)."""
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from zapada.files import atomic_destination, is_lock_file, is_partial_file, write_json_atomically, write_text_atomically


def test_write_json_atomically_leaves_only_the_target(tmp_path):
    target = tmp_path / "folder" / "obra.json"
    write_json_atomically(target, {"a": "ñ"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": "ñ"}
    assert target.read_text(encoding="utf-8").endswith("\n")
    assert [entry.name for entry in target.parent.iterdir()] == ["obra.json"]


def test_a_failed_write_removes_its_temporary_and_keeps_the_previous_file(tmp_path):
    target = tmp_path / "out.mp4"
    target.write_bytes(b"previous")
    with pytest.raises(OSError), atomic_destination(target) as temporary:
        temporary.write_bytes(b"half")
        raise OSError("disk full")
    assert target.read_bytes() == b"previous"
    assert [entry.name for entry in tmp_path.iterdir()] == ["out.mp4"]


def test_the_temporary_keeps_the_extension_so_tools_can_pick_the_format(tmp_path):
    with atomic_destination(tmp_path / "original.mkv") as temporary:
        assert temporary.suffix == ".mkv" and temporary.parent == tmp_path
        assert is_partial_file(temporary.name)
        temporary.write_bytes(b"video")
    assert (tmp_path / "original.mkv").read_bytes() == b"video"


def test_two_writers_of_the_same_file_never_share_a_temporary(tmp_path):
    with atomic_destination(tmp_path / "obra.json") as first, atomic_destination(tmp_path / "obra.json") as second:
        assert first != second
        first.write_text("1")
        second.write_text("2")


@pytest.mark.parametrize(("name", "is_partial"), [
    (".obra.json.0a1b2c3d.part.json", True), (".audio.wav.0a1b2c3d.part.wav", True), (".obra.json.part", True),
    ("obra.json", False), ("notes.part.json", False), (".hidden", False)])
def test_partial_files_are_recognized_by_name(name, is_partial):
    assert is_partial_file(name) == is_partial


def test_lock_files_are_hidden_and_recognized():
    assert is_lock_file(".obra.json.lock") and not is_lock_file("obra.json")
    assert not is_lock_file(Path("stems.lock").name)


def test_a_replaced_file_keeps_its_permissions(tmp_path):
    target = tmp_path / "shared.txt"
    target.write_text("old")
    target.chmod(0o664)
    write_text_atomically(target, "new")
    assert target.read_text() == "new"
    if os.name == "posix":
        assert target.stat().st_mode & 0o777 == 0o664


def test_json_values_without_an_encoding_go_through_default(tmp_path):
    target = tmp_path / "curation.json"
    write_json_atomically(target, {"gain": Decimal("0.5")}, default=float)
    assert json.loads(target.read_text(encoding="utf-8")) == {"gain": 0.5}
