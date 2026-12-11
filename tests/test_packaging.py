"""The packaging inputs: every pinned download names its sha256, size, license and systems, the self-test command
runs from a checkout, and the engine manifest builder accepts the wheels CPython 3.12 loads."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def load_script(name: str):
    specification = importlib.util.spec_from_file_location(name.replace("-", "_"), REPOSITORY_DIR / "scripts" / name)
    module = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = module
    specification.loader.exec_module(module)
    return module


def test_every_pinned_source_has_a_hash_a_size_a_license_and_its_systems():
    entries = json.loads((REPOSITORY_DIR / "packaging" / "sources.json").read_text(encoding="utf-8"))["files"]
    names = [entry["name"] for entry in entries]
    assert len(names) == len(set(names))
    for entry in entries:
        assert SHA256.match(entry["sha256"]), entry["name"]
        assert entry["size"] > 0 and entry["url"].startswith("https://") and entry["license"]
        assert set(entry["platforms"]) <= {"linux", "win32", "darwin"} and entry["platforms"]


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_each_system_gets_its_python_uv_and_soundfont(platform):
    fetch_sources = load_script("fetch-sources.py")
    build_bundle = load_script("build-bundle.py")
    names = {source.name for source in fetch_sources.load_sources(platform)}
    assert set(build_bundle.ARCHIVES[platform]) <= names
    assert {"MuseScore_General.sf3", "MuseScore_General_License.md"} <= names


@pytest.mark.parametrize(("interpreter", "abi", "loads"), [
    ("cp312", "cp312", True), ("py3", "none", True), ("cp39", "abi3", True), ("cp312", "abi3", True),
    ("cp313", "abi3", False), ("cp311", "cp311", False), ("cp313", "cp313", False),
])
def test_the_manifests_take_the_wheels_python_3_12_loads(interpreter, abi, loads):
    assert load_script("build-engine-manifests.py").runs_on_python(interpreter, abi) is loads


def test_the_self_test_runs_its_checks_and_counts_the_failures(capsys):
    from zapada.app import self_test

    def broken() -> str:
        raise FileNotFoundError("not found")

    assert self_test.run_checks({"good": lambda: "fine", "bad": broken}) == 1
    output = capsys.readouterr().out
    assert "ok   good: fine" in output and "FAIL bad: FileNotFoundError: not found" in output


def test_an_installed_app_rejects_a_library_from_outside_it(tmp_path, monkeypatch):
    from zapada.app import self_test

    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path))
    assert self_test.inside_bundle(tmp_path / "lib" / "libmpv.so.2") == str(tmp_path / "lib" / "libmpv.so.2")
    with pytest.raises(RuntimeError, match="outside the installation"):
        self_test.inside_bundle("/usr/lib/libmpv.so.2")


def make_release_checkout(root: Path, version: str, changelog_version: str) -> Path:
    (root / "pyproject.toml").write_text(f'[project]\nname = "zapada-studio"\nversion = "{version}"\n')
    (root / "CHANGELOG.md").write_text(f"# Changelog\n\n## [Unreleased]\n\n## [{changelog_version}]\n\nFirst.\n")
    return root


def test_this_checkout_releases_its_own_version():
    from zapada import project
    version = project.read_pyproject_field("version")
    assert project.find_release_mismatches(f"v{version}") == []


@pytest.mark.parametrize(("version", "changelog_version", "tag", "expected"), [
    ("1.0.0", "1.0.0", "v1.0.0", 0),
    ("0.1.0", "1.0.0", "v1.0.0", 2),
    ("1.0.0", "0.9.0", "v1.0.0", 1),
    ("1.0.0", "1.0.0", "v1.0.1", 1),
])
def test_a_release_needs_the_tag_pyproject_and_changelog_to_agree(tmp_path, version, changelog_version, tag,
                                                                    expected):
    from zapada import project
    root = make_release_checkout(tmp_path, version, changelog_version)
    assert len(project.find_release_mismatches(tag, root)) == expected


def test_the_installer_builds_stop_on_a_tag_that_is_not_the_version(monkeypatch, capsys):
    check = load_script("check-release-version.py")
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "v0.0.1")
    assert check.main() == 1
    assert "v0.0.1" in capsys.readouterr().err
    monkeypatch.setenv("GITHUB_REF_TYPE", "branch")
    assert check.main() == 0
    assert capsys.readouterr().out.strip() == "1.0.0"


def test_latest_json_is_not_written_for_a_tag_that_is_not_the_version(monkeypatch, tmp_path):
    write_latest = load_script("write-latest-json.py")
    output = tmp_path / "latest.json"
    monkeypatch.setattr(sys, "argv", ["write-latest-json.py", str(output), "--version", "v0.0.1"])
    assert write_latest.main() == 1 and not output.exists()
