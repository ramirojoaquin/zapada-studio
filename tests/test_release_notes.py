"""scripts/extract-release-notes.py (the body of a release and the notes of latest.json) and write-latest-json.py."""
from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from zapada import project
from zapada.runtime import ed25519, release_notes, updates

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


def test_latest_json_carries_the_notes_of_each_language_and_the_app_picks_its_own(tmp_path):
    writer = load_script("write-latest-json")
    package = tmp_path / "Zapada-Studio-1.2.0-x86_64.AppImage"
    package.write_bytes(b"installer")
    translated = {"es": "### Corregido\n\n- \"Comillas\" y 修复\n", "pt_BR": "### Corrigido"}
    text = writer.describe("1.2.0", {"linux-x86_64": package}, "English", translated)
    document = json.loads(text)
    assert document["notes_by_language"] == translated
    assert sum(1 for line in text.splitlines() if line.startswith('"notes_by_language"')) == 1
    update = updates.find_update("1.0.0", document, "linux-x86_64")
    assert update.notes_for("es") == translated["es"].strip() and update.notes_for("de") == "English"
    assert json.loads(writer.describe("1.2.0", {"linux-x86_64": package}))["notes_by_language"] == {}


def test_the_signature_of_latest_json_covers_the_translated_notes(tmp_path):
    writer = load_script("write-latest-json")
    package = tmp_path / "Zapada-Studio-1.2.0-x86_64.AppImage"
    package.write_bytes(b"installer")
    seed = bytes(range(1, 33))
    public = base64.b64encode(ed25519.public_key(seed)).decode()
    content = writer.describe("1.2.0", {"linux-x86_64": package}, "English", {"es": "Notas reales"}).encode()
    signature = base64.b64encode(ed25519.sign(seed, content)).decode()
    assert updates.is_signature_valid(content, signature, public)
    assert not updates.is_signature_valid(content.replace(b"Notas reales", b"Notas falsas"), signature, public)


def make_notes_root(root: Path, version: str, languages: list[str]) -> Path:
    folder = root / "release-notes" / version
    folder.mkdir(parents=True)
    for code in languages:
        (folder / f"{code}.md").write_text(f"### {code}\n\n- Notes.\n", encoding="utf-8")
    return root


def test_the_notes_of_a_version_are_read_by_language_code(tmp_path):
    root = make_notes_root(tmp_path, "1.2.0", ["es", "pt_BR"])
    (root / "release-notes" / "1.2.0" / "de.md").write_text("  \n", encoding="utf-8")
    (root / "release-notes" / "1.2.0" / "en.md").write_text("English is not translated", encoding="utf-8")
    expected = {"es": "### es\n\n- Notes.", "pt_BR": "### pt_BR\n\n- Notes."}
    assert release_notes.read_release_notes("v1.2.0", root) == expected
    assert release_notes.read_release_notes("9.9.9", root) == {}


def test_a_version_needs_the_file_of_each_language_but_english(tmp_path):
    from zapada.runtime.translation_languages import TRANSLATION_TARGETS
    assert len(TRANSLATION_TARGETS) == 31 and "en" not in TRANSLATION_TARGETS
    root = make_notes_root(tmp_path, "1.2.0", list(TRANSLATION_TARGETS))
    assert release_notes.find_missing_languages("1.2.0", root) == []
    assert release_notes.find_release_notes_problems("v1.2.0", root) == []
    (root / "release-notes" / "1.2.0" / "ja.md").unlink()
    (root / "release-notes" / "1.2.0" / "fa.md").write_text("", encoding="utf-8")
    assert release_notes.find_missing_languages("1.2.0", root) == ["ja", "fa"]
    problem, = release_notes.find_release_notes_problems("1.2.0", root)
    assert "release-notes/1.2.0" in problem and "2 languages: ja, fa" in problem
    assert "31 languages" in release_notes.find_release_notes_problems("3.0.0", root)[0]


def test_the_notes_of_the_version_in_the_repository_are_complete_and_free_of_dashes():
    version = project.read_pyproject_field("version")
    folder = release_notes.notes_dir(version)
    if not folder.is_dir():
        pytest.skip("the version in development has no translated notes yet")
    assert release_notes.find_missing_languages(version) == []
    for path in folder.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert "—" not in text and "–" not in text, path.name
        assert text.startswith("### "), path.name


def test_latest_json_is_not_written_while_a_language_lacks_its_notes(monkeypatch, tmp_path, capsys):
    writer = load_script("write-latest-json")
    package = tmp_path / "installer.AppImage"
    package.write_bytes(b"installer")
    output = tmp_path / "latest.json"
    version = project.read_pyproject_field("version")
    monkeypatch.setattr(release_notes, "NOTES_DIR_NAME", "no-such-notes")
    monkeypatch.setattr(sys, "argv", ["write-latest-json.py", str(output), "--version", f"v{version}",
                                      "--asset", f"linux-x86_64={package}"])
    assert writer.main() == 1 and not output.exists()
    assert "31 languages" in capsys.readouterr().err


def test_the_installer_builds_stop_on_a_tag_whose_notes_are_not_translated(monkeypatch, capsys):
    check = load_script("check-release-version")
    version = project.read_pyproject_field("version")
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", f"v{version}")
    monkeypatch.setattr(release_notes, "NOTES_DIR_NAME", "no-such-notes")
    assert check.main() == 1
    assert "31 languages" in capsys.readouterr().err
