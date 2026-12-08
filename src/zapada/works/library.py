"""Biblioteca de obras: encuentra proyectos y obras rápidas, crea carpetas y convierte obras rápidas en proyectos."""
from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from zapada.errors import CodedError
from zapada.runtime import locations
from zapada.works.media import MediaKind, work_kind
from zapada.works.work import WORK_FILE_NAME, WorkPaths, legacy_mix_proxies, mix_proxies

logger = logging.getLogger(__name__)

TRANSCRIPTION_DIR_NAME = "Transcripcion"
NOTE_SOURCES = ("piano-stem", "audio", "notation", "omr", "midi")
OWNED_FOLDER_NAMES = ("Video", TRANSCRIPTION_DIR_NAME, "Partitura")
THUMBNAIL_FILE_NAME = "thumb.jpg"
THUMBNAIL_WIDTH = 480
# Misma proporción que el recuadro de la tarjeta (278 x 158 px, ver library_view.THUMB_HEIGHT).
THUMBNAIL_HEIGHT = round(THUMBNAIL_WIDTH * 158 / 278)
THUMBNAIL_POSITION = 0.2
INVALID_NAME_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class LibraryError(CodedError):
    """Falla de la biblioteca con su código (la app arma el mensaje; ver docs/formats.md)."""


@dataclass(frozen=True)
class WorkEntry:
    root: Path
    title: str
    is_quick: bool
    duration: float
    created: str
    sources: tuple[str, ...] = field(default_factory=tuple)
    video: Path | None = None
    kind: MediaKind = MediaKind.VIDEO
    source_url: str = ""
    original: Path | None = None
    artist: str = ""

    @property
    def paths(self) -> WorkPaths:
        return WorkPaths(self.root)

    @property
    def has_web_source(self) -> bool:
        """Vino de un enlace web (no de un archivo local): es el único caso con un enlace que copiar."""
        return urlparse(self.source_url).scheme in ("http", "https")


def list_available_sources(paths: WorkPaths) -> tuple[str, ...]:
    """Fuentes de notas con archivo .notes.json, en el orden canónico."""
    return tuple(source for source in NOTE_SOURCES if paths.notes_file(source).is_file())


def read_work_entry(root: Path, is_quick: bool) -> WorkEntry | None:
    """Lee una obra; devuelve None (y lo registra) si su obra.json está roto."""
    paths = WorkPaths(root)
    try:
        document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("Se omite la obra %s: no se pudo leer obra.json (%s)", root, error)
        return None
    return WorkEntry(
        root=root,
        title=str(document.get("title") or root.name),
        is_quick=is_quick,
        duration=float(document.get("duration") or 0.0),
        created=str(document.get("created") or ""),
        sources=list_available_sources(paths),
        video=work_video(root, document),
        kind=work_kind(document),
        source_url=str(document.get("source_url") or ""),
        original=root / document["original"] if document.get("original") else None,
        artist=str(document.get("artist") or ""),
    )


def rename_work(root: Path, title: str, artist: str | None = None) -> None:
    """Cambia el título (y, si se da, el artista) de la obra en obra.json (escritura atómica); un título vacío es un
    error."""
    title = title.strip()
    if not title:
        raise LibraryError("title-empty")
    work_file = WorkPaths(root).work_file
    try:
        document = json.loads(work_file.read_text(encoding="utf-8"))
        document["title"] = title
        if artist is not None:
            document["artist"] = artist.strip()
        temporary = work_file.with_name(f".{work_file.name}.part")
        temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(work_file)
    except (OSError, json.JSONDecodeError) as error:
        raise LibraryError("title-save-failed", str(error), path=str(work_file)) from error


PREFERRED_SOURCES = ("piano-stem", "audio", "notation", "omr", "midi")


def pick_default_source(sources: tuple[str, ...], preferred: str = "auto") -> str | None:
    if preferred in sources:
        return preferred
    return next((source for source in PREFERRED_SOURCES if source in sources), None)


def list_midi_sources(paths: WorkPaths) -> tuple[str, ...]:
    """Fuentes de notas que además tienen su .mid exportable, en el orden canónico."""
    return tuple(source for source in list_available_sources(paths) if paths.midi_file(source).is_file())


def work_video(root: Path, document: dict) -> Path | None:
    """Video para la miniatura: el proxy si existe, si no el original; una obra de audio o MIDI no tiene."""
    if work_kind(document) != MediaKind.VIDEO:
        return None
    proxy = Path(document.get("proxy", ""))
    if document.get("proxy") and proxy.is_file():
        return proxy
    original = root / document.get("original", "Video/original.mkv")
    return original if original.is_file() else None


def thumbnail_file(paths: WorkPaths) -> Path:
    """Miniatura de la biblioteca, cacheada en Transcripcion/analysis/thumb.jpg."""
    return paths.analysis_dir / THUMBNAIL_FILE_NAME


def build_thumbnail_command(ffmpeg: str, video: Path, target: Path, seconds: float) -> list[str]:
    """ffmpeg que extrae un cuadro (a THUMBNAIL_WIDTH de ancho) a un archivo parcial; quien lo llama lo renombra
    a target al terminar bien, para que nunca quede una miniatura a medio escribir."""
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, seconds):.2f}", "-i", str(video),
            "-frames:v", "1", "-vf", f"scale={THUMBNAIL_WIDTH}:-2", "-q:v", "4", str(partial_thumbnail(target))]


def partial_thumbnail(target: Path) -> Path:
    return target.with_name(f"{target.stem}.partial{target.suffix}")


def thumbnail_seconds(duration: float) -> float:
    """Cuadro representativo: el 20% de la obra, donde ya suele haber manos sobre el teclado."""
    return duration * THUMBNAIL_POSITION if duration > 0 else 1.0


def find_works_in(base: Path, is_quick: bool) -> list[WorkEntry]:
    if not base.is_dir():
        return []
    entries = []
    for work_file in sorted(base.glob(f"*/{TRANSCRIPTION_DIR_NAME}/{WORK_FILE_NAME}")):
        entry = read_work_entry(work_file.parent.parent, is_quick)
        if entry is not None:
            entries.append(entry)
    return entries


def find_works(projects_root: Path | None = None, quick_root: Path | None = None) -> list[WorkEntry]:
    """Proyectos primero y obras rápidas después, cada grupo de la más nueva a la más vieja. Sin carpetas dadas, las de
    la configuración (zapada.runtime.locations)."""
    projects_root = projects_root or locations.projects_dir()
    quick_root = quick_root or locations.quick_dir()
    projects = find_works_in(projects_root, is_quick=False)
    quick = find_works_in(quick_root, is_quick=True)
    return sorted(projects, key=lambda entry: entry.created, reverse=True) + sorted(
        quick, key=lambda entry: entry.created, reverse=True
    )


def is_quick_work(root: Path) -> bool:
    """La obra está en la carpeta de obras rápidas."""
    return root.parent == locations.quick_dir()


def sanitize_work_name(name: str) -> str:
    """Nombre válido de carpeta: sin separadores ni caracteres de control, sin punto inicial."""
    cleaned = INVALID_NAME_CHARACTERS.sub(" ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lstrip(".").strip()
    if not cleaned:
        raise LibraryError("name-empty")
    return cleaned[:150]


def project_dir_for(name: str, projects_root: Path | None = None) -> Path:
    """Carpeta de un proyecto nuevo; rechaza si ya hay una obra con ese nombre."""
    target = (projects_root or locations.projects_dir()) / sanitize_work_name(name)
    if (target / TRANSCRIPTION_DIR_NAME / WORK_FILE_NAME).exists():
        raise LibraryError("project-exists", path=str(target))
    return target


def quick_dir_for(quick_root: Path | None = None) -> Path:
    """Carpeta única para una obra rápida (fecha y hora más un sufijo corto)."""
    identifier = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    return (quick_root or locations.quick_dir()) / identifier


def convert_quick_to_project(
    quick_root_dir: Path, name: str, projects_root: Path | None = None, quick_root: Path | None = None
) -> Path:
    """Mueve una obra rápida entera a la carpeta de proyectos, con su nombre; se niega a pisar una carpeta existente."""
    projects_root = projects_root or locations.projects_dir()
    quick_root = quick_root or locations.quick_dir()
    source = quick_root_dir.resolve()
    if source.parent != quick_root.resolve():
        raise LibraryError("not-quick-work", path=str(source), quick_root=str(quick_root))
    if not WorkPaths(source).work_file.is_file():
        raise LibraryError("work-file-missing", path=str(source))
    target = projects_root / sanitize_work_name(name)
    if target.exists():
        raise LibraryError("target-exists", path=str(target))
    projects_root.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    logger.info("Obra rápida %s convertida en proyecto %s", source, target)
    return target


def proxy_of(root: Path) -> Path | None:
    """Proxy de la obra si obra.json lo declara dentro de la carpeta de proxies; cualquier otra ruta no es de la obra."""
    try:
        document = json.loads(WorkPaths(root).work_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("No se pudo leer el proxy de %s: %s", root, error)
        return None
    declared = document.get("proxy")
    if not declared:
        return None
    proxy = Path(declared)
    return proxy if proxy.parent == locations.proxies_dir() and proxy.is_file() else None


def work_id_of(root: Path) -> str:
    """El id de la obra (obra.json) o, sin id, el nombre de su carpeta: con la ruta de la obra, nombra sus proxies de
    Optimizar (zapada.works.work.mix_proxy_owner)."""
    try:
        document = json.loads(WorkPaths(root).work_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("No se pudo leer el id de %s: %s", root, error)
        return Path(root).name
    return str(document.get("id") or Path(root).name)


def owned_paths(root: Path) -> list[Path]:
    """Lo que la obra posee en disco: su carpeta entera si solo tiene lo que crea Zapada Studio; si la carpeta guarda
    algo más (un proyecto con archivos propios), solo sus subcarpetas Video, Transcripcion y Partitura."""
    root = root.resolve()
    content = {child.name for child in root.iterdir()}
    if content <= set(OWNED_FOLDER_NAMES):
        return [root]
    return [root / name for name in OWNED_FOLDER_NAMES if (root / name).exists()]


def trash_work(root: Path, move_to_trash: Callable[[Path], bool]) -> None:
    """Manda a la papelera lo que posee la obra (nunca borra de forma permanente).

    Lo primero que falla corta todo con LibraryError y deja el resto en su lugar. Los proxies (el del video y los de
    Optimizar) van al final: si ya no quedó la obra y un proxy no se puede mover, solo se registra."""
    root = Path(root)
    if not WorkPaths(root).work_file.is_file():
        raise LibraryError("work-file-missing", path=str(root))
    work_id = work_id_of(root)
    proxies = ([proxy for proxy in [proxy_of(root)] if proxy is not None] + mix_proxies(root, work_id)
               + legacy_mix_proxies(work_id))
    for path in owned_paths(root):
        if not move_to_trash(path):
            raise LibraryError("trash-failed", path=str(path))
    for proxy in proxies:
        if not move_to_trash(proxy):
            logger.warning("La obra %s se movió a la papelera pero su proxy %s quedó en su lugar", root, proxy)
