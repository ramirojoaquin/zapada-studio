"""Updating the AI engine wheel by wheel: the diff of a new manifest with the installed wheels, what the installed
engine has (the state's list, or its `.dist-info` folders for a state written before it had one), the uninstall by
RECORD, the hard-linked copy that never writes into the live folder and the swap. The last tests replay the real update
from 0.3.1 to 0.3.3 (the win32-cuda manifests both releases published) with the downloads and uv simulated."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from zapada import project
from zapada.runtime import engine_delta, engine_environment, engine_setup, first_start_downloads, gpu_probe
from zapada.runtime.engine_delta import InstalledWheel

MANIFESTS = Path(__file__).parent / "fixtures" / "engine-manifests"
PYPI = "https://files.pythonhosted.org/packages/aa"
RELEASE = f"{project.RELEASES_URL}/download/v1.0"
PYTHON = engine_setup.PYTHON_VERSION


@dataclass(frozen=True)
class Wheel:
    name: str
    filename: str
    sha256: str
    url: str


def wheel(name: str, version: str = "1.0", sha256: str = "a", base_url: str = PYPI) -> Wheel:
    filename = f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
    return Wheel(name, filename, sha256, f"{base_url}/{filename}")


def installed(*wheels: Wheel) -> dict[str, InstalledWheel]:
    return {engine_delta.canonical_name(item.name): InstalledWheel(item.filename, item.sha256) for item in wheels}


def test_an_identical_manifest_changes_nothing():
    wheels = [wheel("numpy-extra"), wheel("torch")]
    delta = engine_delta.diff_wheels(installed(*wheels), wheels)
    assert delta.is_empty and not delta.is_full


def test_two_new_wheels_are_the_only_ones_installed():
    old = [wheel("torch"), wheel("librosa")]
    new = [*old, wheel("ncls"), wheel("sox")]
    delta = engine_delta.diff_wheels(installed(*old), new)
    assert [item.name for item in delta.install] == ["ncls", "sox"] and delta.remove == ()


def test_a_wheel_the_manifest_no_longer_lists_is_uninstalled():
    old = [wheel("torch"), wheel("librosa"), wheel("old-package")]
    delta = engine_delta.diff_wheels(installed(*old), old[:2])
    assert delta.install == () and delta.remove == ("old-package",)


def test_a_changed_sha256_under_the_same_filename_is_installed_again():
    delta = engine_delta.diff_wheels(installed(wheel("sox", sha256="old"), wheel("torch")),
                                     [wheel("sox", sha256="new"), wheel("torch")])
    assert [item.sha256 for item in delta.install] == ["new"] and delta.remove == ("sox",)


def test_a_new_version_replaces_the_old_one():
    delta = engine_delta.diff_wheels(installed(wheel("torch", "2.9")), [wheel("torch", "2.10")])
    assert [item.filename for item in delta.install] == ["torch-2.10-py3-none-any.whl"] and delta.remove == ("torch",)


def test_names_are_compared_as_pip_does():
    old = Wheel("PyYAML", "PyYAML-6.0-py3-none-any.whl", "a", f"{PYPI}/PyYAML-6.0-py3-none-any.whl")
    new = Wheel("pyyaml", old.filename, "a", old.url)
    assert engine_delta.diff_wheels({"pyyaml": InstalledWheel(old.filename, "a")}, [new]).is_empty


def state_for(wheels, variant="cuda", python=PYTHON) -> dict:
    return {"status": "installed", "variant": variant, "python": python,
            "wheels": engine_delta.wheel_entries(wheels)}


def write_dist_info(site_packages: Path, item: Wheel, version: str = "1.0", files: dict[str, bytes] | None = None,
                    direct_url: bool = True) -> Path:
    """A distribution as uv leaves it: its files, a RECORD with their sizes and the local wheel in direct_url.json."""
    module = item.name.replace("-", "_")
    files = files if files is not None else {f"{module}/__init__.py": b"VALUE = 1\n"}
    dist_info = site_packages / f"{module}-{version}.dist-info"
    dist_info.mkdir(parents=True)
    rows = []
    for relative, content in files.items():
        path = site_packages / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        rows.append(f"{relative},sha256=x,{len(content)}")
    if direct_url:
        (dist_info / "direct_url.json").write_text(json.dumps(
            {"url": f"file:///engines/wheels/{item.filename}", "archive_info": {}}), encoding="utf-8")
        rows.append(f"{dist_info.name}/direct_url.json,,")
    rows.append(f"{dist_info.name}/RECORD,,")
    (dist_info / "RECORD").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return dist_info


def test_another_variant_or_python_is_installed_in_full(tmp_path):
    torch = wheel("torch")
    write_dist_info(tmp_path, torch)
    assert engine_delta.installed_wheels(state_for([torch]), tmp_path, "cuda", PYTHON) == installed(torch)
    assert engine_delta.installed_wheels(state_for([torch]), tmp_path, "cpu", PYTHON) is None
    assert engine_delta.installed_wheels(state_for([torch], python="3.11"), tmp_path, "cuda", PYTHON) is None
    assert engine_delta.diff_wheels(None, [torch]).is_full
    assert engine_delta.installed_wheels(None, tmp_path, "cuda", PYTHON) is None
    assert engine_delta.installed_wheels(state_for([torch]), None, "cuda", PYTHON) is None


def test_the_state_list_counts_only_what_site_packages_has(tmp_path):
    torch, gone = wheel("torch"), wheel("gone")
    write_dist_info(tmp_path, torch)
    write_dist_info(tmp_path, wheel("stray"))
    found = engine_delta.installed_wheels(state_for([torch, gone]), tmp_path, "cuda", PYTHON)
    assert found == {"torch": InstalledWheel(torch.filename, "a"), "stray": None}
    delta = engine_delta.diff_wheels(found, [torch, wheel("stray")])
    assert [item.name for item in delta.install] == ["stray"] and delta.remove == ("stray",)


def test_a_state_without_a_list_is_read_from_the_dist_info_folders(tmp_path):
    """A state written by 0.3.3 or before: the filenames uv recorded; the wheels CI rebuilds every release cannot be
    told apart by filename, so only those are installed again."""
    torch, sox = wheel("torch"), wheel("sox", base_url=RELEASE)
    for item in (torch, sox):
        write_dist_info(tmp_path, item)
    old_state = {"status": "installed", "variant": "cuda", "python": PYTHON, "manifest_sha256": "old"}
    found = engine_delta.installed_wheels(old_state, tmp_path, "cuda", PYTHON)
    assert found == {"torch": InstalledWheel(torch.filename), "sox": InstalledWheel(sox.filename)}
    delta = engine_delta.diff_wheels(found, [torch, sox])
    assert [item.name for item in delta.install] == ["sox"] and delta.remove == ("sox",)


def test_a_damaged_or_unknown_distribution_is_installed_again(tmp_path):
    torch, librosa, other = wheel("torch"), wheel("librosa"), wheel("other")
    write_dist_info(tmp_path, torch)
    write_dist_info(tmp_path, librosa)
    write_dist_info(tmp_path, other, direct_url=False)
    (tmp_path / "librosa" / "__init__.py").write_bytes(b"")
    found = engine_delta.installed_wheels({"variant": "cuda", "python": PYTHON}, tmp_path, "cuda", PYTHON)
    assert found == {"torch": InstalledWheel(torch.filename), "librosa": None, "other": None}


def test_a_site_packages_without_any_known_distribution_is_installed_in_full(tmp_path):
    write_dist_info(tmp_path, wheel("other"), direct_url=False)
    assert engine_delta.installed_wheels({"variant": "cuda", "python": PYTHON}, tmp_path, "cuda", PYTHON) is None


def test_uninstall_removes_the_record_files_their_bytecode_and_empty_folders(tmp_path):
    shared = "vendor/__init__.py"
    write_dist_info(tmp_path, wheel("vendor-a"), files={shared: b"", "vendor/a/core.py": b"A = 1\n",
                                                        "bin/tool-a": b"#!python\n"})
    write_dist_info(tmp_path, wheel("vendor-b"), files={shared: b"", "vendor/b/core.py": b"B = 1\n"})
    cache = tmp_path / "vendor" / "a" / "__pycache__"
    cache.mkdir()
    (cache / f"core.cpython-{sys.version_info.major}{sys.version_info.minor}.pyc").write_bytes(b"pyc")
    engine_delta.uninstall(tmp_path, ["vendor-a"])
    assert not (tmp_path / "vendor" / "a").exists() and not (tmp_path / "bin").exists()
    assert not (tmp_path / "vendor_a-1.0.dist-info").exists()
    assert (tmp_path / shared).is_file() and (tmp_path / "vendor" / "b" / "core.py").is_file()
    engine_delta.uninstall(tmp_path, ["vendor-b", "not-installed"])
    assert sorted(path.name for path in tmp_path.iterdir()) == []


def test_a_record_path_outside_site_packages_is_never_touched(tmp_path):
    site_packages = tmp_path / "site-packages"
    outside = tmp_path / "keep.txt"
    outside.write_text("mine", encoding="utf-8")
    dist_info = write_dist_info(site_packages, wheel("tool"))
    with (dist_info / "RECORD").open("a", encoding="utf-8") as record:
        record.write("../keep.txt,,4\n")
    engine_delta.uninstall(site_packages, ["tool"])
    assert outside.read_text(encoding="utf-8") == "mine"


def tree_digest(folder: Path) -> dict[str, str]:
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in folder.rglob("*") if path.is_file()}


def test_the_linked_copy_is_updated_without_touching_the_live_folder(tmp_path):
    live, partial, staging = tmp_path / "site-packages", tmp_path / "partial", tmp_path / "staging"
    write_dist_info(live, wheel("keep"), files={"keep/__init__.py": b"KEEP = 1\n", "shared/__init__.py": b"old\n"})
    write_dist_info(live, wheel("change"), files={"change/__init__.py": b"OLD = 1\n"})
    before = tree_digest(live)
    engine_delta.link_tree(live, partial)
    assert (partial / "keep" / "__init__.py").stat().st_ino == (live / "keep" / "__init__.py").stat().st_ino
    engine_delta.uninstall(partial, ["change"])
    write_dist_info(staging, wheel("change"), version="2.0", files={"change/__init__.py": b"NEW = 2\n",
                                                                     "shared/__init__.py": b"new\n"})
    engine_delta.move_tree(staging, partial)
    assert tree_digest(live) == before
    assert (partial / "change" / "__init__.py").read_bytes() == b"NEW = 2\n"
    assert (partial / "shared" / "__init__.py").read_bytes() == b"new\n" and not staging.exists()
    assert sorted(engine_delta.dist_infos(partial)) == ["change", "keep"]
    engine_delta.swap_in(partial, live)
    assert (live / "change" / "__init__.py").read_bytes() == b"NEW = 2\n" and not partial.exists()
    assert not engine_delta.old_folder(live).exists()


def test_a_file_system_without_hard_links_gets_a_copy(tmp_path, monkeypatch):
    live = tmp_path / "live"
    write_dist_info(live, wheel("keep"))

    def refuse(source, target):
        raise OSError("hard links are not supported here")

    monkeypatch.setattr(os, "link", refuse)
    assert engine_delta.link_tree(live, tmp_path / "copy") == len(tree_digest(live))
    assert tree_digest(tmp_path / "copy") == tree_digest(live)


def test_a_swap_interrupted_between_its_renames_is_undone(tmp_path):
    live = tmp_path / "site-packages"
    old = engine_delta.old_folder(live)
    old.mkdir()
    (old / "module.py").write_text("", encoding="utf-8")
    engine_delta.restore_interrupted_swap(live)
    assert (live / "module.py").is_file() and not old.exists()
    engine_delta.restore_interrupted_swap(live)
    assert live.is_dir()


# The real update from 0.3.1 to 0.3.3: same 127 wheels, the 2 CI rebuilds (ncls and sox) with new bytes.

def release_manifest(version: str) -> dict:
    return json.loads((MANIFESTS / f"{version}-win32-cuda.json").read_text(encoding="utf-8"))


def write_engine(site_packages: Path, manifest: dict) -> None:
    for entry in manifest["wheels"]:
        write_dist_info(site_packages, Wheel(entry["name"], entry["filename"], entry["sha256"], entry["url"]),
                        version=entry["version"])


@pytest.fixture
def updated_app(tmp_path, monkeypatch):
    """An app with the 0.3.1 engine installed, started with the 0.3.3 manifest; downloads and uv simulated."""
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    (manifests / f"{engine_setup.platform_key()}-cuda.json").write_text(json.dumps(release_manifest("v0.3.3")),
                                                                      encoding="utf-8")
    monkeypatch.setenv(engine_setup.MANIFEST_VARIABLE, str(manifests))
    monkeypatch.setenv("ZAPADA_ENGINES_DIR", str(tmp_path / "engines"))
    monkeypatch.setattr(first_start_downloads, "pending_downloads", lambda *arguments, **keywords: [])
    monkeypatch.setattr(engine_setup, "check_engine",
                        lambda site_packages, variant, environ=None, on_event=None: {
                            "ok": True, "device": "cuda", "detail": ""})
    monkeypatch.setattr(engine_environment, "activate", lambda environ=None: None)
    by_filename = {entry["filename"]: entry for entry in release_manifest("v0.3.3")["wheels"]}
    requested = []

    def download(files, directory, on_bytes, on_active=None):
        requested.extend(files)
        directory.mkdir(parents=True, exist_ok=True)
        for model_file in files:
            (directory / model_file.name).write_bytes(b"wheel")

    def install(wheel_files, target, environ=None, on_installed=None):
        for wheel_file in wheel_files:
            entry = by_filename[wheel_file.name]
            write_dist_info(target, Wheel(entry["name"], entry["filename"], entry["sha256"], entry["url"]),
                            version=entry["version"], files={f"{entry['name']}.new": b"0.3.3"})

    monkeypatch.setattr(engine_setup, "download_files", download)
    monkeypatch.setattr(engine_setup, "install_wheels", install)
    site_packages = tmp_path / "engines" / "site-packages"
    write_engine(site_packages, release_manifest("v0.3.1"))
    return site_packages, requested


def selection():
    return gpu_probe.Selection("cuda", "NVIDIA GeForce RTX 3070", "620.73")


REBUILT = ["ncls-0.0.71-cp312-cp312-win_amd64.whl", "sox-1.5.0-py3-none-any.whl"]


@pytest.mark.parametrize("has_wheel_list", [True, False], ids=["state-with-wheels", "state-of-0.3.1"])
def test_the_update_from_0_3_1_to_0_3_3_downloads_only_the_two_rebuilt_wheels(updated_app, has_wheel_list):
    site_packages, requested = updated_app
    old = release_manifest("v0.3.1")
    engine_setup.write_state({"status": "installed", "variant": "cuda", "backend": "cuda", "gfx": "",
                              "python": "3.12", "manifest_sha256": "sha of the 0.3.1 manifest", "failed_downloads": [],
                              **({"wheels": [{"filename": entry["filename"], "sha256": entry["sha256"]}
                                             for entry in old["wheels"]]} if has_wheel_list else {})})
    assert engine_setup.needs_setup()
    plan = engine_setup.make_plan(selection())
    new_sizes = {entry["filename"]: entry["size"] for entry in release_manifest("v0.3.3")["wheels"]}
    assert plan.is_update and sorted(item.filename for item in plan.delta.install) == REBUILT
    assert plan.delta.remove == ("ncls", "sox")
    assert plan.download_bytes == sum(new_sizes[name] for name in REBUILT) < 10_000_000
    assert sum(new_sizes.values()) > 2_800_000_000
    assert plan.to_payload()["is_update"] is True
    state = engine_setup.install_engines(plan)
    assert sorted(model_file.name for model_file in requested) == REBUILT
    assert state["status"] == "installed" and len(state["wheels"]) == 127
    assert (site_packages / "sox.new").read_bytes() == b"0.3.3" and len(engine_delta.dist_infos(site_packages)) == 127
    assert not engine_setup.needs_setup()


def test_a_manifest_that_only_changes_its_metadata_downloads_nothing(updated_app):
    _site_packages, requested = updated_app
    manifest_file = next(Path(os.environ[engine_setup.MANIFEST_VARIABLE]).iterdir())
    current = release_manifest("v0.3.3")
    engine_setup.write_state({"status": "installed", "variant": "cuda", "gfx": "", "python": "3.12",
                              "manifest_sha256": hashlib.sha256(manifest_file.read_bytes()).hexdigest(),
                              "wheels": [{"filename": entry["filename"], "sha256": entry["sha256"]}
                                         for entry in current["wheels"]]})
    manifest_file.write_text(json.dumps({**current, "lock_sha256": "0" * 64, "download_size": 1}), encoding="utf-8")
    assert not engine_setup.needs_setup()
    assert engine_setup.read_state()["manifest_sha256"] == hashlib.sha256(manifest_file.read_bytes()).hexdigest()
    assert engine_setup.setup_mode() is None and requested == []


def block_renames(monkeypatch, blocked: Path, failures: int) -> None:
    """Path.replace that another process blocks: the first `failures` renames of `blocked` raise PermissionError, as
    Windows does while an antivirus holds a file of the folder."""
    real_replace = Path.replace
    left = [failures]

    def replace(source: Path, target: Path) -> Path:
        if source == blocked and left[0]:
            left[0] -= 1
            raise PermissionError(32, "The process cannot access the file", str(source))
        return real_replace(source, target)

    monkeypatch.setattr(Path, "replace", replace)


def make_swap_folders(tmp_path: Path) -> tuple[Path, Path]:
    live, partial = tmp_path / "site-packages", tmp_path / "site-packages.partial"
    for folder, content in ((live, "old"), (partial, "new")):
        folder.mkdir()
        (folder / "engine.py").write_text(content, encoding="utf-8")
    return live, partial


def test_a_rename_blocked_twice_is_retried_and_the_swap_succeeds(tmp_path, monkeypatch):
    live, partial = make_swap_folders(tmp_path)
    block_renames(monkeypatch, live, failures=2)
    waits = []
    engine_delta.swap_in(partial, live, sleep=waits.append)
    assert waits == list(engine_delta.RENAME_RETRY_SECONDS[:2])
    assert (live / "engine.py").read_text(encoding="utf-8") == "new" and not engine_delta.old_folder(live).exists()


def test_a_live_engine_that_stays_blocked_is_left_as_it_was(tmp_path, monkeypatch):
    live, partial = make_swap_folders(tmp_path)
    block_renames(monkeypatch, live, failures=99)
    waits = []
    with pytest.raises(PermissionError):
        engine_delta.swap_in(partial, live, sleep=waits.append)
    assert waits == list(engine_delta.RENAME_RETRY_SECONDS)
    assert (live / "engine.py").read_text(encoding="utf-8") == "old" and partial.is_dir()


def test_a_new_engine_that_cannot_take_its_place_brings_the_old_one_back(tmp_path, monkeypatch):
    live, partial = make_swap_folders(tmp_path)
    block_renames(monkeypatch, partial, failures=99)
    with pytest.raises(PermissionError):
        engine_delta.swap_in(partial, live, sleep=lambda seconds: None)
    assert (live / "engine.py").read_text(encoding="utf-8") == "old" and not engine_delta.old_folder(live).exists()


def test_needs_engine_scan_only_for_a_state_without_wheels_and_a_new_manifest(updated_app):
    old_state = {"status": "installed", "variant": "cuda", "gfx": "", "python": "3.12", "manifest_sha256": "old"}
    engine_setup.write_state(old_state)
    assert engine_setup.needs_engine_scan()
    engine_setup.write_state({**old_state, "wheels": []})
    assert not engine_setup.needs_engine_scan()
    manifest_file = next(Path(os.environ[engine_setup.MANIFEST_VARIABLE]).iterdir())
    engine_setup.write_state({**old_state, "manifest_sha256": hashlib.sha256(manifest_file.read_bytes()).hexdigest()})
    assert not engine_setup.needs_engine_scan()


def test_linking_a_tree_tells_how_many_files_it_linked_of_the_total(tmp_path):
    live = tmp_path / "live"
    write_dist_info(live, wheel("keep"), files={"keep/__init__.py": b"1\n", "keep/more.py": b"2\n"})
    reported = []
    engine_delta.link_tree(live, tmp_path / "copy", lambda done, total: reported.append((done, total)))
    total = len(tree_digest(live))
    assert reported[0] == (1, total) and reported[-1] == (total, total) and len(reported) == total


def test_the_packages_in_place_are_counted_by_their_dist_info_and_a_missing_folder_has_none(tmp_path):
    assert engine_delta.count_dist_infos(tmp_path / "later") == 0
    write_dist_info(tmp_path, wheel("one"))
    write_dist_info(tmp_path, wheel("two"))
    assert engine_delta.count_dist_infos(tmp_path) == 2
