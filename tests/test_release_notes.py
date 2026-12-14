"""scripts/extract-release-notes.py (the body of a release and the notes of latest.json) and write-latest-json.py."""
from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from zapada.runtime import ed25519, updates

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


extractor = load_script("extract-release-notes")

CHANGELOG = """# Changelog

## [Unreleased]

### Added

- Something next.

## [1.2.0]

### Fixed

- A thing with a [link](https://example.com/a b).

### Changed

- Another thing.

## [1.1.0]

### Added

- Old.

## [1.0.0]

"""


def test_the_section_of_a_version_comes_out_without_its_heading_or_the_next_section():
    notes = extractor.extract_notes(CHANGELOG, "1.2.0")
    assert notes.startswith("### Fixed") and notes.endswith("- Another thing.\n")
    assert "## [" not in notes and "Old." not in notes and "Something next" not in notes


def test_a_tag_with_v_finds_the_same_section_and_the_last_section_is_read_to_the_end():
    assert extractor.extract_notes(CHANGELOG, "v1.1.0") == "### Added\n\n- Old.\n"
    assert extractor.extract_notes(CHANGELOG + "- Last line.\n", "1.0.0") == "- Last line.\n"


def test_a_prefix_of_a_version_is_not_the_version():
    with pytest.raises(extractor.NotesError):
        extractor.extract_notes(CHANGELOG, "1.2")


def test_a_missing_or_empty_section_fails():
    with pytest.raises(extractor.NotesError, match="no section"):
        extractor.extract_notes(CHANGELOG, "9.9.9")
    with pytest.raises(extractor.NotesError, match="empty"):
        extractor.extract_notes(CHANGELOG, "1.0.0")


def test_the_command_writes_the_notes_and_exits_with_an_error_for_a_missing_version(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    output = tmp_path / "notes.md"
    command = [sys.executable, str(SCRIPTS / "extract-release-notes.py"), "--changelog", str(changelog)]
    done = subprocess.run([*command, "v1.2.0", "--output", str(output)], capture_output=True, text=True)
    assert done.returncode == 0 and output.read_text(encoding="utf-8").startswith("### Fixed")
    failed = subprocess.run([*command, "v3.0.0", "--output", str(tmp_path / "none.md")], capture_output=True,
                            text=True)
    assert failed.returncode == 1 and "no section" in failed.stderr and not (tmp_path / "none.md").exists()


def test_the_real_changelog_opens_with_the_unreleased_section():
    changelog = (SCRIPTS.parent / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    sections = [line for line in changelog if line.startswith("## ")]
    assert sections[0] == "## [Unreleased]"


def test_latest_json_carries_the_notes_on_one_line_and_the_app_reads_them(tmp_path):
    writer = load_script("write-latest-json")
    package = tmp_path / "Zapada-Studio-1.2.0-x86_64.AppImage"
    package.write_bytes(b"installer")
    notes = '### Fixed\n\n- "Quotes", \\ and a line\n'
    text = writer.describe("1.2.0", {"linux-x86_64": package}, notes)
    document = json.loads(text)
    assert document["notes"] == notes
    assert sum(1 for line in text.splitlines() if line.startswith('"notes"')) == 1
    assert len([line for line in text.splitlines() if '"key": "linux-x86_64"' in line]) == 1
    update = updates.find_update("1.0.0", document, "linux-x86_64")
    assert update.notes == notes.strip()


def test_the_signature_of_latest_json_covers_the_notes(tmp_path):
    writer = load_script("write-latest-json")
    package = tmp_path / "Zapada-Studio-1.2.0-x86_64.AppImage"
    package.write_bytes(b"installer")
    seed = bytes(range(1, 33))
    public = base64.b64encode(ed25519.public_key(seed)).decode()
    content = writer.describe("1.2.0", {"linux-x86_64": package}, "Real notes").encode()
    signature = base64.b64encode(ed25519.sign(seed, content)).decode()
    assert updates.is_signature_valid(content, signature, public)
    assert not updates.is_signature_valid(content.replace(b"Real notes", b"Other notes"), signature, public)
