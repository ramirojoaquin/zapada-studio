"""Library of works: finds projects and quick works, creates their folders and turns quick works into projects."""
from __future__ import annotations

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
from zapada.separation import stems
from zapada.works.media import MediaKind, work_kind
from zapada.works.multitrack import build_lanes
from zapada.works.work import (
    NOTE_SOURCES,
    TRANSCRIPTION_DIR_NAME,
    VIDEO_DIR_NAME,
    WORK_FILE_NAME,
    WorkPaths,
    mix_proxies,
    playback_video,
    read_work_document,
    resolve_work_path,
    update_work_document,
)

logger = logging.getLogger(__name__)

OWNED_FOLDER_NAMES = (VIDEO_DIR_NAME, TRANSCRIPTION_DIR_NAME)
THUMBNAIL_FILE_NAME = "thumb.jpg"
THUMBNAIL_WIDTH = 480
# Width over height of the thumbnail; the library card sizes its picture box with it (app/library/library_view.py).
THUMBNAIL_ASPECT_RATIO = 278 / 158
THUMBNAIL_HEIGHT = round(THUMBNAIL_WIDTH / THUMBNAIL_ASPECT_RATIO)
THUMBNAIL_POSITION = 0.2
INVALID_NAME_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class LibraryError(CodedError):
    """A library failure with its code (the app builds the message; see docs/formats.md)."""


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
    # The tracks the work shows (the lanes of its multitrack, see count_work_tracks), how many have notes, and whether
    # they come from a separation: a band work has its tracks transcribed and no notes source of the whole work, and
    # its card must not say it is not transcribed.
    track_count: int = 0
    transcribed_track_count: int = 0
    has_separated_tracks: bool = False
    # When the work was last opened in the app (ISO 8601, as `created`); empty if it never was.
    opened: str = ""

    @property
    def paths(self) -> WorkPaths:
        return WorkPaths(self.root)

    @property
    def has_web_source(self) -> bool:
        """It came from a web link (not a local file): the only case with a link to copy."""
        return urlparse(self.source_url).scheme in ("http", "https")


def list_available_sources(paths: WorkPaths) -> tuple[str, ...]:
    """Notes sources that have a .notes.json file, in the canonical order."""
    return tuple(source for source in NOTE_SOURCES if paths.notes_file(source).is_file())


def count_transcribed_tracks(paths: WorkPaths) -> int:
    """Tracks with their own notes; the lines of a section (`track-<track>~<n>`) are not tracks of their own."""
    return sum("~" not in path.name for path in paths.midi_dir.glob("track-*.notes.json"))


@dataclass(frozen=True)
class WorkTrackCount:
    """The tracks of a work as the user sees them: `total` is the number of lanes of the multitrack (the header shows
    the same), `transcribed` how many of them have notes, `separated` whether they come from a separation."""

    total: int
    transcribed: int
    separated: bool


def count_work_tracks(paths: WorkPaths) -> WorkTrackCount:
    """The tracks the library card and the work header count: the lanes of the multitrack. A work without a readable
    stems.json has no lanes, so its tracks are the ones with their own notes (`track-<track>.notes.json`)."""
    if stems.read_manifest_or_none(paths.stems_manifest_file) is None:
        notes = count_transcribed_tracks(paths)
        return WorkTrackCount(total=notes, transcribed=notes, separated=False)
    try:
        lanes = build_lanes(paths.root)
    except CodedError as error:
        logger.warning("Counting the tracks of the work %s: %s", paths.root, error)
        return WorkTrackCount(total=0, transcribed=0, separated=True)
    return WorkTrackCount(total=len(lanes), transcribed=sum(lane.has_notes for lane in lanes), separated=True)


def read_work_entry(root: Path, is_quick: bool) -> WorkEntry | None:
    """Reads one work for the library; None (and a log line) if its work.json is broken, so one bad work never empties
    the whole library."""
    paths = WorkPaths(root)
    try:
        document = read_work_document(paths)
    except CodedError as error:
        logger.warning("Skipping the work %s: %s", root, error)
        return None
    tracks = count_work_tracks(paths)
    return WorkEntry(
        root=root,
        title=str(document.get("title") or root.name),
        is_quick=is_quick,
        duration=read_duration(document, root),
        created=str(document.get("created") or ""),
        sources=list_available_sources(paths),
        video=playback_video(paths, document),
        kind=work_kind(document),
        source_url=str(document.get("source_url") or ""),
        original=resolve_work_path(root, document["original"]) if document.get("original") else None,
        artist=str(document.get("artist") or ""),
        track_count=tracks.total,
        transcribed_track_count=tracks.transcribed,
        has_separated_tracks=tracks.separated,
        opened=str(document.get("opened") or ""),
    )


def read_duration(document: dict, root: Path) -> float:
    """The `duration` of work.json in seconds; 0 (and a log line) if it is not a number."""
    try:
        return float(document.get("duration") or 0.0)
    except (TypeError, ValueError):
        logger.warning("Invalid duration in the work %s: %r", root, document.get("duration"))
        return 0.0


def rename_work(root: Path, title: str, artist: str | None = None) -> None:
    """Changes the title (and, if given, the artist) of the work in work.json; an empty title is an error."""
    title = title.strip()
    if not title:
        raise LibraryError("title-empty")
    paths = WorkPaths(root)

    def apply(document: dict) -> None:
        document["title"] = title
        if artist is not None:
            document["artist"] = artist.strip()

    try:
        update_work_document(paths, apply)
    except (OSError, CodedError) as error:
        raise LibraryError("title-save-failed", str(error), path=str(paths.work_file)) from error


def pick_default_source(sources: tuple[str, ...], preferred: str = "auto") -> str | None:
    """The source a work opens with: the preferred one if the work has it, otherwise the first in canonical order."""
    if preferred in sources:
        return preferred
    return next((source for source in NOTE_SOURCES if source in sources), None)


def list_midi_sources(paths: WorkPaths) -> tuple[str, ...]:
    """Notes sources that also have their exportable .mid, in the canonical order."""
    return tuple(source for source in list_available_sources(paths) if paths.midi_file(source).is_file())


def thumbnail_file(paths: WorkPaths) -> Path:
    """Library thumbnail, cached in Transcription/analysis/thumb.jpg."""
    return paths.analysis_dir / THUMBNAIL_FILE_NAME


def build_thumbnail_command(ffmpeg: str, video: Path, output: Path, seconds: float) -> list[str]:
    """ffmpeg that extracts a frame (THUMBNAIL_WIDTH wide) to `output`, the temporary of an atomic write
    (zapada.files): the caller renames it when it succeeds, so a half-written thumbnail never remains."""
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, seconds):.2f}", "-i", str(video),
            "-frames:v", "1", "-vf", f"scale={THUMBNAIL_WIDTH}:-2", "-q:v", "4", str(output)]


def thumbnail_seconds(duration: float) -> float:
    """Representative frame: 20% of the work, where there are usually hands on the keyboard already."""
    return duration * THUMBNAIL_POSITION if duration > 0 else 1.0


def find_works_in(base: Path, is_quick: bool) -> list[WorkEntry]:
    """The works of a library folder."""
    if not base.is_dir():
        return []
    entries = []
    for root in sorted(path for path in base.iterdir() if path.is_dir() and not path.name.startswith(".")):
        if not (root / TRANSCRIPTION_DIR_NAME / WORK_FILE_NAME).is_file():
            continue
        entry = read_work_entry(root, is_quick)
        if entry is not None:
            entries.append(entry)
    return entries


def find_works(projects_root: Path | None = None, quick_root: Path | None = None) -> list[WorkEntry]:
    """Every work, projects first and quick works after, each group from newest to oldest (`sort_works` orders them
    for the library). Without given folders, those of the configuration (zapada.runtime.locations)."""
    projects_root = projects_root or locations.projects_dir()
    quick_root = quick_root or locations.quick_dir()
    projects = find_works_in(projects_root, is_quick=False)
    quick = find_works_in(quick_root, is_quick=True)
    return sorted(projects, key=lambda entry: entry.created, reverse=True) + sorted(
        quick, key=lambda entry: entry.created, reverse=True
    )


def record_work_opened(root: Path) -> None:
    """Stamps `opened` in the work.json with the current local time, for the "Recently opened" order of the library."""
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    update_work_document(WorkPaths(root), lambda document: document.__setitem__("opened", stamp))


SORT_ADDED = "added"
SORT_OPENED = "opened"
SORT_TITLE = "title"
SORT_ARTIST = "artist"
SORT_DURATION = "duration"
SORT_KEYS = (SORT_ADDED, SORT_OPENED, SORT_TITLE, SORT_ARTIST, SORT_DURATION)
DEFAULT_SORT = SORT_ADDED


def sort_works(entries: list[WorkEntry], sort_key: str = DEFAULT_SORT) -> list[WorkEntry]:
    """A new list in the order of `sort_key`: newest added or opened first, titles and artists A to Z (works without
    an artist, or never opened, go last), longest first. Ties break by title and then by folder, so the order is the
    same on every scan. An unknown key sorts as the default."""
    def tie_break(entry: WorkEntry) -> tuple[str, str]:
        return entry.title.casefold(), str(entry.root)

    def newest_first(stamp_of: Callable[[WorkEntry], str]) -> list[WorkEntry]:
        # A stable reverse sort keeps the title order of equal stamps; an empty stamp is the smallest and ends last.
        return sorted(sorted(entries, key=tie_break), key=stamp_of, reverse=True)

    if sort_key == SORT_OPENED:
        return newest_first(lambda entry: entry.opened)
    if sort_key == SORT_TITLE:
        return sorted(entries, key=tie_break)
    if sort_key == SORT_ARTIST:
        return sorted(entries, key=lambda entry: (not entry.artist, entry.artist.casefold(), *tie_break(entry)))
    if sort_key == SORT_DURATION:
        return sorted(entries, key=lambda entry: (-entry.duration, *tie_break(entry)))
    return newest_first(lambda entry: entry.created)


def is_quick_work(root: Path) -> bool:
    """The work is in the quick works folder."""
    return root.parent == locations.quick_dir()


def sanitize_work_name(name: str) -> str:
    """Valid folder name: no separators or control characters, no leading dot."""
    cleaned = INVALID_NAME_CHARACTERS.sub(" ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lstrip(".").strip()
    if not cleaned:
        raise LibraryError("name-empty")
    return cleaned[:150]


def project_dir_for(name: str, projects_root: Path | None = None) -> Path:
    """Folder of a new project; rejects it if a work with that name already exists."""
    target = (projects_root or locations.projects_dir()) / sanitize_work_name(name)
    if (target / TRANSCRIPTION_DIR_NAME / WORK_FILE_NAME).exists():
        raise LibraryError("project-exists", path=str(target))
    return target


def quick_dir_for(quick_root: Path | None = None) -> Path:
    """Unique folder for a quick work (date and time plus a short suffix)."""
    identifier = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    return (quick_root or locations.quick_dir()) / identifier


def convert_quick_to_project(
    quick_root_dir: Path, name: str, projects_root: Path | None = None, quick_root: Path | None = None
) -> Path:
    """Moves a whole quick work to the projects folder, with its name; it refuses to overwrite an existing folder."""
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
    logger.info("Quick work %s converted into the project %s", source, target)
    return target


def proxy_of(root: Path) -> Path | None:
    """The work's proxy if work.json declares one inside the proxies folder; any other path is not the work's."""
    try:
        document = read_work_document(WorkPaths(root))
    except CodedError as error:
        logger.warning("Could not read the proxy of %s: %s", root, error)
        return None
    declared = document.get("proxy")
    if not declared:
        return None
    proxy = Path(declared)
    return proxy if proxy.parent == locations.proxies_dir() and proxy.is_file() else None


def work_id_of(root: Path) -> str:
    """The work's id (work.json) or, without one, the name of its folder: with the work's path, it names its Optimize
    proxies (zapada.works.work.mix_proxy_owner)."""
    try:
        document = read_work_document(WorkPaths(root))
    except CodedError as error:
        logger.warning("Could not read the id of %s: %s", root, error)
        return Path(root).name
    return str(document.get("id") or Path(root).name)


def owned_paths(root: Path) -> list[Path]:
    """What the work owns on disk: its whole folder if it only holds what Zapada Studio creates; if the folder keeps
    anything else (a project with the user's own files), only its Video and Transcription subfolders."""
    root = root.resolve()
    content = {child.name for child in root.iterdir()}
    if content <= set(OWNED_FOLDER_NAMES):
        return [root]
    return [root / name for name in OWNED_FOLDER_NAMES if (root / name).exists()]


def trash_work(root: Path, move_to_trash: Callable[[Path], bool]) -> None:
    """Sends to the trash what the work owns (never deletes permanently).

    The first thing that fails stops everything with LibraryError and leaves the rest in place. The proxies (the video's
    and the Optimize ones) go last: if the work is gone and a proxy cannot be moved, it is only logged."""
    root = Path(root)
    if not WorkPaths(root).work_file.is_file():
        raise LibraryError("work-file-missing", path=str(root))
    work_id = work_id_of(root)
    proxies = [proxy for proxy in [proxy_of(root)] if proxy is not None] + mix_proxies(root, work_id)
    for path in owned_paths(root):
        if not move_to_trash(path):
            raise LibraryError("trash-failed", path=str(path))
    for proxy in proxies:
        if not move_to_trash(proxy):
            logger.warning("The work %s went to the trash but its proxy %s stayed in place", root, proxy)
