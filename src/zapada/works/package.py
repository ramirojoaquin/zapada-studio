"""Paquete de obra `.zapada` (COMP-30): un zip con lo que hace falta para llevar una obra a otra máquina o a otra
persona, y su importación.

Lleva todo lo de `Transcripcion/` salvo lo que se regenera (caché de análisis, copias de seguridad, renders de partes y
temporales): metadatos, estado del mezclador y de la vista (`view.json`), marcadores y loops, anotaciones, notas,
letra, acordes y estructura (partitura, tempo, informes). El audio (el original de `Video/`, `audio.wav` y las pistas
separadas) es opcional. Importar un paquete sin audio crea la obra con su `source_url` y la app baja el audio con el
paso `fetch`. Formato en docs/formats.md ("Paquete de obra").
"""
from __future__ import annotations

import json
import os
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

from zapada.errors import CodedError
from zapada.project import read_version
from zapada.runtime import locations
from zapada.works.library import TRANSCRIPTION_DIR_NAME, sanitize_work_name
from zapada.works.work import WORK_FILE_NAME, WorkPaths

PACKAGE_EXTENSION = ".zapada"
MANIFEST_NAME = "package.json"
FORMAT_VERSION = 1
VIDEO_DIR_NAME = "Video"
EXCLUDED_DIRECTORIES = ("analysis", "backups", "midi/renders")
EXCLUDED_SUFFIXES = (".tmp",)
STORED_SUFFIXES = (".flac", ".mkv", ".mp4", ".webm", ".m4a", ".mp3", ".ogg", ".opus", ".jpg", ".png")


class PackageError(CodedError):
    """El paquete no se pudo armar o leer."""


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
        """La obra quedó sin audio y sabe de dónde bajarlo."""
        return not self.manifest.includes_audio and bool(self.manifest.source_url)


def is_audio_file(relative: PurePosixPath) -> bool:
    """Lo que pesa y se puede volver a sacar de la fuente: el original, el audio.wav y las pistas separadas."""
    parts = relative.parts
    if parts[0] == VIDEO_DIR_NAME:
        return True
    if parts[0] != TRANSCRIPTION_DIR_NAME or len(parts) < 2:
        return False
    return parts[1] == "audio.wav" or (parts[1] == "stems" and relative.suffix == ".flac")


def is_excluded(relative: PurePosixPath) -> bool:
    text = relative.as_posix()
    if relative.suffix in EXCLUDED_SUFFIXES:
        return True
    return any(text.startswith(f"{TRANSCRIPTION_DIR_NAME}/{directory}/") for directory in EXCLUDED_DIRECTORIES)


def packaged_files(work_root: Path, include_audio: bool) -> list[Path]:
    """Archivos de la obra que van al paquete, ordenados."""
    selected = []
    for path in sorted(Path(work_root).rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = PurePosixPath(path.relative_to(work_root).as_posix())
        if relative.parts[0] not in (VIDEO_DIR_NAME, TRANSCRIPTION_DIR_NAME) or is_excluded(relative):
            continue
        if include_audio or not is_audio_file(relative):
            selected.append(path)
    return selected


def read_work_document(paths: WorkPaths) -> dict:
    try:
        return json.loads(paths.work_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PackageError("package-work-unreadable", str(error), path=str(paths.work_file)) from error


def portable_work_document(document: dict) -> dict:
    """obra.json sin lo que solo vale en esta máquina: la ruta absoluta del proxy de edición."""
    return {**document, "proxy": ""}


def export_package(work_root: Path, destination: Path, include_audio: bool = True) -> PackageManifest:
    """Escribe el paquete en `destination` (atómico) y devuelve su manifiesto."""
    paths = WorkPaths(Path(work_root))
    document = read_work_document(paths)
    files = packaged_files(paths.root, include_audio)
    manifest = PackageManifest(
        title=str(document.get("title") or paths.root.name), source_url=str(document.get("source_url") or ""),
        includes_audio=include_audio, created=datetime.now().astimezone().isoformat(timespec="seconds"),
        app_version=read_version(), file_count=len(files))
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(temporary, "w") as archive:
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
        os.replace(temporary, destination)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise PackageError("export-unwritable", str(error), path=str(destination)) from error
    return manifest


def read_manifest(archive: zipfile.ZipFile, source: Path) -> PackageManifest:
    try:
        payload = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
    except (KeyError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise PackageError("package-unreadable", str(error), path=str(source)) from error
    if payload.get("version") != FORMAT_VERSION:
        raise PackageError("package-version-unsupported", version=str(payload.get("version")))
    return PackageManifest(
        title=str(payload.get("title") or source.stem), source_url=str(payload.get("source_url") or ""),
        includes_audio=bool(payload.get("includes_audio")), created=str(payload.get("created") or ""),
        app_version=str(payload.get("app_version") or ""), file_count=int(payload.get("files") or 0))


def safe_member_path(name: str, source: Path) -> PurePosixPath:
    """La ruta de un miembro del zip, sin salirse de la carpeta de destino ni tocar nada fuera de `Video/` y
    `Transcripcion/`."""
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name or relative.parts[0] not in (
            VIDEO_DIR_NAME, TRANSCRIPTION_DIR_NAME):
        raise PackageError("package-unsafe-entry", name, path=str(source), entry=name)
    return relative


def free_work_directory(title: str, projects_root: Path) -> Path:
    """Carpeta de proyecto libre para el título: el nombre, o el nombre con un número si ya hay una obra así."""
    base = sanitize_work_name(title)
    candidate = projects_root / base
    number = 2
    while candidate.exists():
        candidate = projects_root / f"{base} {number}"
        number += 1
    return candidate


def import_package(source: Path, projects_root: Path | None = None) -> ImportedPackage:
    """Crea la obra del paquete como proyecto nuevo (nunca pisa una obra existente) y devuelve su carpeta."""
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
        if not any(relative.as_posix() == f"{TRANSCRIPTION_DIR_NAME}/{WORK_FILE_NAME}" for _, relative in members):
            raise PackageError("package-unreadable", "falta obra.json", path=str(source))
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
        except (OSError, zipfile.BadZipFile) as error:
            shutil.rmtree(staging, ignore_errors=True)
            raise PackageError("package-unwritable", str(error), path=str(root)) from error
    return ImportedPackage(root, manifest)
