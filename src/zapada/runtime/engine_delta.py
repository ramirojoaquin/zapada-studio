"""Updates an installed AI engine wheel by wheel (`zapada.runtime.engine_setup`): which wheels of a new manifest are
already installed, and how the new `site-packages` is built from the live one without ever writing into it.

What is installed: `state.json` lists the wheels of the live `site-packages` (filename and sha256). A state without
that list (written by 0.3.3 or before) is read from the `.dist-info` folders: the wheel's filename comes from
`direct_url.json` (uv records the local file it installed) and every file of its `RECORD` must be there with its size.
A filename only proves the bytes on an index that never replaces a file (PyPI, the PyTorch and AMD indexes); the wheels
CI builds from source are published again by every release with other bytes, so without a sha256 they are reinstalled.

The diff (`diff_wheels`) installs the wheels that are new or changed (another filename or sha256), uninstalls the ones
the manifest no longer lists and those it changes, and leaves the rest alone.

The update never touches the live folder: `link_tree` fills `site-packages.partial` with hard links to its files (no
copy, no disk: the same files under a second name; a copy where the file system has no hard links), the uninstall
removes names from the copy (its `RECORD`, like pip), uv installs the new wheels into an empty `site-packages.staging`
and `move_tree` renames them into the copy. Nothing ever opens a linked file for writing (removing or renaming over a
name leaves the other name's file as it was, and Python writes its bytecode to a temporary it renames), so the live
folder stays intact until `swap_in` puts the copy in its place.

On Windows a folder cannot be renamed while a process holds one of its files open (a loaded DLL). No process of the
app does at that moment: the app and its own processes (player, live piano, tuner, loaders) never import the engine's
native packages (tests/test_architecture.py), and the queue starts `install-engines` only once every other step
(with the engine workers it started) has ended, and holds the steps behind it. An antivirus or an indexer may still
hold a file for a moment, so each rename is retried a few times before failing. Standard library only.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import unquote, urlparse

from zapada import project

logger = logging.getLogger(__name__)

DIST_INFO_SUFFIX = ".dist-info"
RECORD_FILE = "RECORD"
DIRECT_URL_FILE = "direct_url.json"
OLD_SUFFIX = ".old"
REBUILT_WHEELS_URL = f"{project.RELEASES_URL}/download/"
# Waits before each new try of a rename that another process blocks (an antivirus scanning a new file).
RENAME_RETRY_SECONDS = (0.2, 0.5, 1.0, 2.0)


class ManifestWheel(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def filename(self) -> str: ...

    @property
    def sha256(self) -> str: ...

    @property
    def url(self) -> str: ...


@dataclass(frozen=True)
class InstalledWheel:
    """A wheel of the live engine; `sha256` is empty when only its filename is known (read from its `.dist-info`)."""

    filename: str
    sha256: str = ""


@dataclass(frozen=True)
class WheelDelta[WheelType: ManifestWheel]:
    """What turns the installed engine into the manifest's: `install` the wheels to install, `remove` the
    distributions (canonical names) to uninstall first. `is_full` when nothing installed is reused."""

    install: tuple[WheelType, ...]
    remove: tuple[str, ...]
    is_full: bool

    @property
    def is_empty(self) -> bool:
        return not self.is_full and not self.install and not self.remove


def canonical_name(name: str) -> str:
    """The name pip compares distributions by (PEP 503): `PyYAML`, `pyyaml` and `py_yaml` are the same one."""
    return re.sub(r"[-_.]+", "-", name).lower()


def filename_name(filename: str) -> str:
    """The distribution of a wheel filename (its first field, PEP 427)."""
    return canonical_name(filename.split("-", 1)[0])


def is_rebuilt_each_release(wheel: ManifestWheel) -> bool:
    """A wheel CI builds from source and every release publishes again, with other bytes under the same filename."""
    return wheel.url.startswith(REBUILT_WHEELS_URL)


def is_same_wheel(installed: InstalledWheel | None, wheel: ManifestWheel) -> bool:
    if installed is None or installed.filename != wheel.filename:
        return False
    return installed.sha256 == wheel.sha256 if installed.sha256 else not is_rebuilt_each_release(wheel)


def diff_wheels[WheelType: ManifestWheel](installed: Mapping[str, InstalledWheel | None] | None,
                                           wheels: Sequence[WheelType]) -> WheelDelta[WheelType]:
    """`installed` has every distribution of the live engine by canonical name (None when it cannot be told which
    wheel it came from); None means nothing can be reused."""
    if installed is None:
        return WheelDelta(tuple(wheels), (), True)
    wanted = {canonical_name(wheel.name): wheel for wheel in wheels}
    install = tuple(wheel for name, wheel in wanted.items() if not is_same_wheel(installed.get(name), wheel))
    changed = {canonical_name(wheel.name) for wheel in install}
    remove = tuple(sorted(name for name in installed if name not in wanted or name in changed))
    return WheelDelta(install, remove, False)


def wheel_entries(wheels: Iterable[ManifestWheel]) -> list[dict]:
    """The `wheels` of state.json."""
    return [{"filename": wheel.filename, "sha256": wheel.sha256} for wheel in wheels]


def dist_infos(site_packages: Path) -> dict[str, Path]:
    """Every `.dist-info` folder of `site-packages` by the canonical name of its distribution."""
    found = {}
    for entry in site_packages.iterdir():
        if entry.name.endswith(DIST_INFO_SUFFIX) and entry.is_dir():
            name, _, _version = entry.name.removesuffix(DIST_INFO_SUFFIX).rpartition("-")
            found[canonical_name(name)] = entry
    return found


def count_dist_infos(site_packages: Path) -> int:
    """How many distributions `site-packages` has so far (0 if the folder does not exist yet): a cheap look at the top
    level only, to follow an install that reports nothing while it works."""
    try:
        with os.scandir(site_packages) as entries:
            return sum(1 for entry in entries if entry.name.endswith(DIST_INFO_SUFFIX))
    except FileNotFoundError:
        return 0


def installed_wheels(state: Mapping | None, site_packages: Path | None, variant: str,
                     python: str) -> dict[str, InstalledWheel | None] | None:
    """What the live engine has, for `diff_wheels`; None when nothing of it can be reused: no engine, or one of
    another variant or Python (that one is installed again in full)."""
    if state is None or site_packages is None or state.get("variant") != variant or state.get("python") != python:
        return None
    present = dist_infos(site_packages)
    listed = state.get("wheels")
    if isinstance(listed, list):
        recorded = {filename_name(entry["filename"]): InstalledWheel(entry["filename"], entry["sha256"])
                    for entry in listed}
        return {name: recorded.get(name) for name in present}
    derived = {name: wheel_from_dist_info(site_packages, dist_info) for name, dist_info in present.items()}
    return derived if any(derived.values()) else None


def wheel_from_dist_info(site_packages: Path, dist_info: Path) -> InstalledWheel | None:
    """The wheel a distribution was installed from, by the filename uv recorded in `direct_url.json`; None if that is
    missing or a file of its `RECORD` is missing or has another size (a damaged install is installed again)."""
    try:
        url = json.loads((dist_info / DIRECT_URL_FILE).read_text(encoding="utf-8"))["url"]
        rows = read_record(dist_info)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    filename = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    if not filename.endswith(".whl"):
        return None
    for path, size in record_files(site_packages, rows):
        try:
            if size is not None and os.stat(path).st_size != size:
                return None
        except OSError:
            return None
    return InstalledWheel(filename)


def read_record(dist_info: Path) -> list[tuple[str, int | None]]:
    """The files of a distribution as its `RECORD` lists them (path relative to site-packages, size if recorded)."""
    with (dist_info / RECORD_FILE).open(encoding="utf-8", newline="") as record:
        return [(row[0], int(row[2]) if len(row) > 2 and row[2] else None) for row in csv.reader(record) if row]


def record_files(site_packages: Path, rows: Iterable[tuple[str, int | None]]) -> list[tuple[str, int | None]]:
    """The rows of a `RECORD` as absolute paths, without those that point outside `site_packages` (a script some
    installer put in `../../bin`). Plain strings: a large engine lists tens of thousands of files."""
    root = os.path.join(site_packages, "")
    files = []
    for relative, size in rows:
        path = os.path.normpath(os.path.join(root, relative))
        if path.startswith(root):
            files.append((path, size))
    return files


def link_tree(source: Path, target: Path, on_progress: Callable[[int, int], None] | None = None) -> int:
    """Fills the new folder `target` with hard links to every file of `source`; returns how many files had to be
    copied instead (a file system without hard links). `on_progress(done, total)` is called as the files are linked
    (the app has tens of thousands, and on a slow disk with an antivirus scanning each link it takes minutes)."""
    listing = [(Path(folder), files) for folder, _folders, files in os.walk(source)]
    total = sum(len(files) for _folder, files in listing)
    copied = done = 0
    for folder, files in listing:
        destination = target / folder.relative_to(source)
        destination.mkdir(parents=True, exist_ok=True)
        for name in files:
            try:
                os.link(folder / name, destination / name)
            except OSError:
                shutil.copy2(folder / name, destination / name)
                copied += 1
            done += 1
            if on_progress is not None:
                on_progress(done, total)
    return copied


def uninstall(site_packages: Path, names: Iterable[str]) -> None:
    """Uninstalls the distributions `names` from `site-packages` by their `RECORD`, like pip: their files, the
    bytecode of their modules, the folders left empty and the `.dist-info`. A file another distribution also lists
    (a shared namespace `__init__.py`) stays. Only removes names, so a linked file stays intact under its other name."""
    present = dist_infos(site_packages)
    leaving = {name: present[name] for name in names if name in present}
    kept = {path for name, dist_info in present.items() if name not in leaving
            for path in record_paths(site_packages, dist_info)}
    folders: set[Path] = set()
    for dist_info in leaving.values():
        for path in record_paths(site_packages, dist_info):
            if path in kept:
                continue
            file = Path(path)
            file.unlink(missing_ok=True)
            folders.add(file.parent)
            if file.suffix == ".py":
                cache = file.parent / "__pycache__"
                for compiled in cache.glob(f"{file.stem}.*.pyc"):
                    compiled.unlink()
                folders.add(cache)
        shutil.rmtree(dist_info)
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        remove_empty_folders(folder, site_packages)


def record_paths(site_packages: Path, dist_info: Path) -> list[str]:
    try:
        rows = read_record(dist_info)
    except OSError:
        return []
    return [path for path, _size in record_files(site_packages, rows)]


def remove_empty_folders(folder: Path, root: Path) -> None:
    """Removes `folder` and its parents up to `root` (excluded) while they are empty."""
    while folder != root and folder.is_relative_to(root) and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def move_tree(source: Path, target: Path) -> None:
    """Moves every file of `source` into `target` at the same relative path, renaming over what is there (the old
    name is replaced, its file is never written), and removes `source`."""
    for folder, _folders, files in os.walk(source):
        destination = target / Path(folder).relative_to(source)
        destination.mkdir(parents=True, exist_ok=True)
        for name in files:
            os.replace(Path(folder) / name, destination / name)
    shutil.rmtree(source)


def old_folder(live: Path) -> Path:
    return live.with_name(live.name + OLD_SUFFIX)


def rename(source: Path, target: Path, sleep: Callable[[float], None] = time.sleep) -> None:
    """`source.replace(target)`, tried again after each wait of RENAME_RETRY_SECONDS while another process blocks it
    (PermissionError: Windows refuses to rename a folder with a file open); the last refusal propagates."""
    for wait in RENAME_RETRY_SECONDS:
        try:
            source.replace(target)
            return
        except PermissionError as error:
            logger.warning("Renaming %s is blocked (%s); trying again in %s s", source, error, wait)
            sleep(wait)
    source.replace(target)


def swap_in(partial: Path, live: Path, sleep: Callable[[float], None] = time.sleep) -> None:
    """Puts `partial` in place of `live` with two renames (the live one goes to `<live>.old` until the new one is in
    place, then it is deleted); `restore_interrupted_swap` undoes an interruption between them. If the first rename
    stays blocked, the live engine is left as it was."""
    old = old_folder(live)
    shutil.rmtree(old, ignore_errors=True)
    if live.exists():
        rename(live, old, sleep)
    try:
        rename(partial, live, sleep)
    except OSError:
        restore_interrupted_swap(live)
        raise
    shutil.rmtree(old, ignore_errors=True)


def restore_interrupted_swap(live: Path) -> None:
    """Brings back the previous engine if a swap stopped between its two renames."""
    old = old_folder(live)
    if not live.exists() and old.is_dir():
        old.replace(live)
