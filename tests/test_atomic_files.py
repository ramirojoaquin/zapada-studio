"""Atomic writes: no leftover temporary files, the mode is kept and a failure leaves the old content."""
from __future__ import annotations

import json
import os

import pytest

from zapada.runtime import atomic_files


def test_write_json_atomically_creates_folder_and_leaves_no_temporary(tmp_path):
    target = tmp_path / "deep" / "state.json"
    atomic_files.write_json_atomically(target, {"name": "café"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"name": "café"}
    assert [entry.name for entry in target.parent.iterdir()] == ["state.json"]


def test_write_text_atomically_keeps_existing_mode(tmp_path):
    target = tmp_path / "shared.txt"
    target.write_text("old")
    target.chmod(0o664)
    atomic_files.write_text_atomically(target, "new")
    assert target.read_text() == "new"
    if os.name == "posix":
        assert target.stat().st_mode & 0o777 == 0o664


def test_failed_write_keeps_old_content_and_removes_temporary(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("old")

    def fail(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(atomic_files.os, "replace", fail)
    with pytest.raises(OSError):
        atomic_files.write_text_atomically(target, "new")
    assert target.read_text() == "old"
    assert [entry.name for entry in tmp_path.iterdir()] == ["state.json"]
