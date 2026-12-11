"""Work package `.zapada` (COMP-30): a zip with what it takes to bring a work to another machine or another person,
and its import.

It carries all of `Transcription/` except what is regenerated or transient (analysis caches, backups, part renders,
temporaries of interrupted writes and locks): metadata, mixer and view state (`view.json`), markers and loops,
annotations, notes, lyrics, chords and structure (score, tempo, reports). The audio (the original in `Video/`,
`audio.wav` and the separated tracks) is optional, and so are the person's own recordings (microphone and camera takes)
and practice history, which stay out unless asked for: a package is often shared with someone else. Nothing that only
makes sense on this machine goes in (the proxy path, a `file://` source). Importing a package without audio creates the
work with its `source_url` and the app downloads the audio with the `fetch` step. Format in docs/formats.md ("Work
package").
"""
from __future__ import annotations

import json
import os
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from zapada.errors import CodedError
from zapada.files import atomic_destination, is_lock_file, is_partial_file
from zapada.project import read_version
from zapada.runtime import locations
from zapada.works.library import sanitize_work_name
from zapada.works.work import (
    LEGACY_TRANSCRIPTION_DIR_NAME,
    LEGACY_WORK_FILE_NAME,
    TRANSCRIPTION_DIR_NAME,
    VIDEO_DIR_NAME,
    WORK_FILE_NAME,
    WorkPaths,
    migrate_legacy_layout,
    require_work_document,
)

PACKAGE_EXTENSION = ".zapada"
MANIFEST_NAME = "package.json"
FORMAT_VERSION = 1
EXCLUDED_DIRECTORIES = ("backups", "midi/renders")
ANALYSIS_DIR_NAME = "analysis"
# What `analysis/` keeps that cannot be read again without the audio, or not at all: the chords and the sections with
# the user's edits. The rest of it (thumbnail, spectrogram, peaks) are caches the work rebuilds.
KEPT_ANALYSIS_FILES = ("chords.json", "structure.json")
# The person's own recordings and practice history, inside `Transcription/`: only with `include_takes`.
PERSONAL_FILES = ("takes.json", "practice.json")
PERSONAL_DIRECTORIES = ("takes",)
# Limits of an import, checked before anything is written: a package may come from anywhere.
MAX_ENTRIES = 100_000
FREE_SPACE_MARGIN_BYTES = 256 * 1024 * 1024
BYTES_PER_MB = 1024 * 1024
EXCLUDED_SUFFIXES = (".tmp",)
STORED_SUFFIXES = (".flac", ".mkv", ".mp4", ".webm", ".m4a", ".mp3", ".ogg", ".opus", ".jpg", ".png")


class PackageError(CodedError):
    """The package could not be built or read."""


@dataclass(frozen=True)
class PackageManifest:
    title: str
    source_url: str
    includes_audio: bool
    created: str
    app_version: str
    file_count: int

    def to_payload(self) -> dict:
        return {"version": FORMAT_VERSION, "title": self.title, "source_url": self.source_url,
                "includes_audio": self.includes_audio, "created": self.created, "app_version": self.app_version,
                "files": self.file_count}


@dataclass(frozen=True)
class ImportedPackage:
    root: Path
    manifest: PackageManifest

    @property
    def needs_audio_download(self) -> bool:
        """The work has no audio and knows where to download it from (never a file of another machine)."""
        return not self.manifest.includes_audio and bool(shareable_source_url(self.manifest.source_url))


def is_audio_file(relative: PurePosixPath) -> bool:
    """What is heavy and can be obtained again from the source: the original, audio.wav and the separated tracks."""
    parts = relative.parts
    if parts[0] == VIDEO_DIR_NAME:
        return True
    if parts[0] != TRANSCRIPTION_DIR_NAME or len(parts) < 2:
        return False
    return parts[1] == "audio.wav" or (parts[1] == "stems" and relative.suffix == ".flac")


def is_excluded(relative: PurePosixPath) -> bool:
    """What the package never carries: regenerated folders and caches, temporaries and locks."""
    text = relative.as_posix()
    if relative.suffix in EXCLUDED_SUFFIXES or is_partial_file(relative.name) or is_lock_file(relative.name):
        return True
    if text.startswith(f"{TRANSCRIPTION_DIR_NAME}/{ANALYSIS_DIR_NAME}/"):
        return relative.parent.name != ANALYSIS_DIR_NAME or relative.name not in KEPT_ANALYSIS_FILES
    return any(text.startswith(f"{TRANSCRIPTION_DIR_NAME}/{directory}/") for directory in EXCLUDED_DIRECTORIES)


def is_personal_file(relative: PurePosixPath) -> bool:
    """The person's takes (microphone and camera) and practice history."""
    parts = relative.parts
    if parts[0] != TRANSCRIPTION_DIR_NAME or len(parts) < 2:
        return False
    return (len(parts) == 2 and parts[1] in PERSONAL_FILES) or (len(parts) > 2 and parts[1] in PERSONAL_DIRECTORIES)


def packaged_files(work_root: Path, include_audio: bool, include_takes: bool = False) -> list[Path]:
    """The work's files that go into the package, sorted."""
    selected = []
    for path in sorted(Path(work_root).rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = PurePosixPath(path.relative_to(work_root).as_posix())
        if relative.parts[0] not in (VIDEO_DIR_NAME, TRANSCRIPTION_DIR_NAME) or is_excluded(relative):
            continue
        if (include_audio or not is_audio_file(relative)) and (include_takes or not is_personal_file(relative)):
            selected.append(path)
    return selected


def shareable_source_url(source_url: str) -> str:
    """The source a package can carry: a web link, never a `file://` path of this machine (it names the person's
    folders and is of no use elsewhere)."""
    return "" if urlparse(source_url).scheme == "file" else source_url


def portable_work_document(document: dict) -> dict:
    """work.json without what is only valid on this machine: the absolute path of the editing proxy and a local
    source."""
    return {**document, "proxy": "", "source_url": shareable_source_url(str(document.get("source_url") or ""))}


def export_package(work_root: Path, destination: Path, include_audio: bool = True,
                   include_takes: bool = False) -> PackageManifest:
    """Writes the package to `destination` (atomically) and returns its manifest. The takes and the practice history
    go in only with `include_takes`."""
    paths = WorkPaths(Path(work_root))
    document = require_work_document(paths)
    files = packaged_files(paths.root, include_audio, include_takes)
    manifest = PackageManifest(
        title=str(document.get("title") or paths.root.name),
        source_url=shareable_source_url(str(document.get("source_url") or "")), includes_audio=include_audio,
        created=datetime.now().astimezone().isoformat(timespec="seconds"),
        app_version=read_version(), file_count=len(files))
    try:
        with atomic_destination(destination) as temporary, zipfile.ZipFile(temporary, "w") as archive:
            archive.writestr(MANIFEST_NAME, json.dumps(manifest.to_payload(), ensure_ascii=False, indent=2),
                             compress_type=zipfile.ZIP_DEFLATED)
            for path in files:
                relative = path.relative_to(paths.root).as_posix()
                if path == paths.work_file:
                    archive.writestr(relative, json.dumps(portable_work_document(document), ensure_ascii=False,
                                                          indent=2), compress_type=zipfile.ZIP_DEFLATED)
                    continue
                kind = zipfile.ZIP_STORED if path.suffix.lower() in STORED_SUFFIXES else zipfile.ZIP_DEFLATED
                archive.write(path, relative, compress_type=kind)
    except OSError as error:
        raise PackageError("export-unwritable", str(error), path=str(destination)) from error
    return manifest


def read_manifest(archive: zipfile.ZipFile, source: Path) -> PackageManifest:
    """The manifest of a package, which may come from anywhere: any shape other than the contract's is
    `package-unreadable`, never a raw exception."""
    try:
        payload = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
    except (KeyError, ValueError) as error:
        raise PackageError("package-unreadable", str(error), path=str(source)) from error
    if not isinstance(payload, dict):
        raise PackageError("package-unreadable", f"{MANIFEST_NAME} is not an object", path=str(source))
    if payload.get("version") != FORMAT_VERSION:
        raise PackageError("package-version-unsupported", version=str(payload.get("version")))
    try:
        file_count = int(payload.get("files") or 0)
    except (TypeError, ValueError) as error:
        raise PackageError("package-unreadable", str(error), path=str(source)) from error
    return PackageManifest(
        title=str(payload.get("title") or source.stem), source_url=str(payload.get("source_url") or ""),
        includes_audio=bool(payload.get("includes_audio")), created=str(payload.get("created") or ""),
        app_version=str(payload.get("app_version") or ""), file_count=file_count)


def safe_member_path(name: str, source: Path) -> PurePosixPath:
    """The path of a zip member, never leaving the destination folder nor touching anything outside `Video/` and
    `Transcription/` (or the legacy `Transcripcion/` of an older package, migrated after extracting)."""
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name or relative.parts[0] not in (
            VIDEO_DIR_NAME, TRANSCRIPTION_DIR_NAME, LEGACY_TRANSCRIPTION_DIR_NAME):
        raise PackageError("package-unsafe-entry", name, path=str(source), entry=name)
    return relative


def check_import_size(members: list[tuple[zipfile.ZipInfo, PurePosixPath]], projects_root: Path) -> None:
    """Refuses a package with more entries than any work has, or whose extracted size (the sizes its entries declare,
    which zipfile never reads past) does not fit in the free space of the library with a margin. Raises PackageError."""
    if len(members) > MAX_ENTRIES:
        raise PackageError("package-too-many-entries", count=str(len(members)))
    needed = sum(info.file_size for info, _ in members)
    existing = next(folder for folder in (projects_root, *projects_root.parents) if folder.exists())
    free = shutil.disk_usage(existing).free
    if needed + FREE_SPACE_MARGIN_BYTES > free:
        raise PackageError("package-no-space", f"{needed} bytes needed, {free} free", path=str(projects_root),
                           needed_mb=str(needed // BYTES_PER_MB + 1), free_mb=str(free // BYTES_PER_MB))


def free_work_directory(title: str, projects_root: Path) -> Path:
    """A free project folder for the title: the name, or the name with a number if a work already has it."""
    base = sanitize_work_name(title)
    candidate = projects_root / base
    number = 2
    while candidate.exists():
        candidate = projects_root / f"{base} {number}"
        number += 1
    return candidate


def import_package(source: Path, projects_root: Path | None = None) -> ImportedPackage:
    """Creates the package's work as a new project (never over an existing work) and returns it."""
    source = Path(source)
    projects_root = projects_root or locations.projects_dir()
    try:
        archive = zipfile.ZipFile(source)
    except (OSError, zipfile.BadZipFile) as error:
        raise PackageError("package-unreadable", str(error), path=str(source)) from error
    with archive:
        manifest = read_manifest(archive, source)
        members = [(info, safe_member_path(info.filename, source)) for info in archive.infolist()
                   if not info.is_dir() and info.filename != MANIFEST_NAME]
        work_files = {f"{directory}/{name}" for directory in (TRANSCRIPTION_DIR_NAME, LEGACY_TRANSCRIPTION_DIR_NAME)
                      for name in (WORK_FILE_NAME, LEGACY_WORK_FILE_NAME)}
        if not any(relative.as_posix() in work_files for _, relative in members):
            raise PackageError("package-unreadable", "work.json is missing", path=str(source))
        check_import_size(members, projects_root)
        root = free_work_directory(manifest.title, projects_root)
        staging = projects_root / f".{root.name}.importing"
        try:
            shutil.rmtree(staging, ignore_errors=True)
            for info, relative in members:
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as member, target.open("wb") as output:
                    shutil.copyfileobj(member, output, length=1024 * 1024)
            os.replace(staging, root)
            migrate_legacy_layout(root)
        except (OSError, zipfile.BadZipFile) as error:
            shutil.rmtree(staging, ignore_errors=True)
            raise PackageError("package-unwritable", str(error), path=str(root)) from error
    return ImportedPackage(root, manifest)
