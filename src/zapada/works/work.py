"""Paths of a work folder and the single owner of its work.json. Contract in docs/formats.md.

Every reader of work.json goes through `read_work_document`, which validates its shape, and every writer through
`update_work_document`, which holds the file's inter-process lock for the whole read-modify-write: the app (mixer,
title, lyrics language) and the background steps (fetch, detect-mode) update the same file at the same time.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import file_lock, write_json_atomically
from zapada.runtime import locations
from zapada.works.media import MediaKind, work_kind

logger = logging.getLogger(__name__)

WORK_FILE_NAME = "work.json"
VIDEO_DIR_NAME = "Video"
TRANSCRIPTION_DIR_NAME = "Transcription"
# Names that works written before the English layout used: `migrate_legacy_layout` renames them on opening.
LEGACY_WORK_FILE_NAME = "obra.json"
LEGACY_TRANSCRIPTION_DIR_NAME = "Transcripcion"
BACKUP_DIR_NAME = "backups"
ANALYSIS_DIR_NAME = "analysis"
BEATS_FILE_NAME = "beats.json"
AUDIO_FILE_NAME = "audio.wav"
# Notes sources of a work (`midi/<source>.notes.json`) in the order a viewer picks one: the separated piano (Transkun
# over the piano stem) wins over the mix, and an imported score over a MIDI file.
PIANO_STEM_SOURCE = "piano-stem"
SCORE_NOTE_SOURCES = ("notation", "omr")
NOTE_SOURCES = (PIANO_STEM_SOURCE, "audio", *SCORE_NOTE_SOURCES, "midi")
# The sources the `score` step engraves, in the order it picks one: an imported score already brings its engraving.
NOTE_SOURCE_ORDER = tuple(source for source in NOTE_SOURCES if source not in SCORE_NOTE_SOURCES)
# Error code of a work.json that exists but is not a readable JSON object.
WORK_FILE_UNREADABLE = "work-file-unreadable"
# Hexadecimal characters of the work path hash in the name of its Optimize proxies.
WORK_PATH_HASH_LENGTH = 10
# Characters of a work id that never go into the name of one of its proxies.
UNSAFE_FILE_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9_.-]+")
# The key of zapada.audio.mix_proxy.proxy_key: 12 hexadecimal characters.
MIX_PROXY_KEY_PATTERN = "[0-9a-f]{12}"


def mix_proxy_owner(root: Path, work_id: str) -> str:
    """Prefix of a work's proxies (video and Optimize): its id, reduced to characters valid in a file name on every
    system (a site's id may carry separators), and a stable hash of the absolute path of its folder. Two works with the
    same id (the same imported file name in different folders) never share proxies."""
    digest = hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:WORK_PATH_HASH_LENGTH]
    safe_id = UNSAFE_FILE_NAME_CHARACTERS.sub("-", work_id).strip("-") or "work"
    return f"{safe_id}-{digest}"


def mix_proxy_path(root: Path, work_id: str, key: str) -> Path:
    """Optimize proxy of a work for one mixer configuration (key from zapada.audio.mix_proxy.proxy_key)."""
    return locations.proxies_dir() / f"{mix_proxy_owner(root, work_id)}-mix-{key}.flac"


def mix_proxies(root: Path, work_id: str) -> list[Path]:
    """The Optimize proxies of a work, of any configuration."""
    pattern = re.compile(rf"{re.escape(mix_proxy_owner(root, work_id))}-mix-{MIX_PROXY_KEY_PATTERN}\.flac")
    return _proxies_matching(pattern)


def _proxies_matching(pattern: re.Pattern) -> list[Path]:
    proxies = locations.proxies_dir()
    if not proxies.is_dir():
        return []
    return sorted(path for path in proxies.iterdir() if pattern.fullmatch(path.name))


@dataclass(frozen=True)
class WorkPaths:
    root: Path

    @property
    def video_dir(self) -> Path:
        return self.root / VIDEO_DIR_NAME

    @property
    def transcription_dir(self) -> Path:
        return self.root / TRANSCRIPTION_DIR_NAME

    @property
    def work_file(self) -> Path:
        return self.transcription_dir / WORK_FILE_NAME

    @property
    def pending_mode_file(self) -> Path:
        """The mode detected while work.json does not exist yet (detection runs once the audio is ready while fetch
        goes on with the video): fetch moves it into work.json when it writes it (docs/formats.md, "Mode of the
        work")."""
        return self.transcription_dir / "mode.pending.json"

    def find_original(self) -> Path | None:
        """The original file of the work (Video/original.<ext>: mkv for a video, the audio's extension or .mid)."""
        return next((path for path in sorted(self.video_dir.glob("original.*")) if path.is_file()), None)

    @property
    def markers_file(self) -> Path:
        return self.transcription_dir / "markers.json"

    @property
    def practice_file(self) -> Path:
        """Practice history and click settings of the work (docs/formats.md, "practice.json")."""
        return self.transcription_dir / "practice.json"

    @property
    def takes_file(self) -> Path:
        """Manifest of the takes recorded over the work (docs/formats.md, "Recorded takes")."""
        return self.transcription_dir / "takes.json"

    @property
    def takes_dir(self) -> Path:
        return self.transcription_dir / "takes"

    @property
    def annotations_file(self) -> Path:
        """Text annotations anchored to an instant or a range (docs/formats.md, "Annotations")."""
        return self.transcription_dir / "annotations.json"

    @property
    def backups_dir(self) -> Path:
        """Copies of what a redo replaced, one folder per redo (docs/formats.md, "Transcription/backups/")."""
        return self.transcription_dir / BACKUP_DIR_NAME

    @property
    def audio_file(self) -> Path:
        return self.transcription_dir / AUDIO_FILE_NAME

    @property
    def clean_audio_file(self) -> Path:
        """Cleaned audio (hum, noise and clicks) written by `clean-audio`, kept apart from the original."""
        return self.transcription_dir / "audio-clean.flac"

    @property
    def clean_audio_report_file(self) -> Path:
        """What `clean-audio` cleaned, with the measurements before and after."""
        return self.transcription_dir / "audio-clean.json"

    @property
    def lyrics_file(self) -> Path:
        """Lyrics of the lead vocals: lines, words and syllables with their times (docs/formats.md)."""
        return self.transcription_dir / "lyrics" / "lyrics.json"

    @property
    def provided_lyrics_file(self) -> Path:
        """The lyrics the user chose (LRCLIB, pasted text or a file), which the lyrics engine aligns to the audio."""
        return self.transcription_dir / "lyrics" / "provided.json"

    @property
    def midi_dir(self) -> Path:
        return self.transcription_dir / "midi"

    @property
    def tracks_manifest_file(self) -> Path:
        """Which separated tracks were transcribed, with what and when (docs/formats.md, "tracks.json")."""
        return self.midi_dir / "tracks.json"

    @property
    def score_dir(self) -> Path:
        return self.transcription_dir / "score"

    def score_file(self, source: str, suffix: str) -> Path:
        """A score output of a notes source: `score/<source>.<suffix>` (musicxml, pdf)."""
        return self.score_dir / f"{source}.{suffix}"

    def tempo_file(self, source: str) -> Path:
        """Beats and bars of the score of a notes source (docs/formats.md, "score/<source>.tempo.json")."""
        return self.score_dir / f"{source}.tempo.json"

    def parts_file(self, source: str) -> Path:
        """The parts of the full score of a notes source."""
        return self.score_dir / f"{source}.parts.json"

    def sync_file(self, source: str) -> Path:
        """Anchors (bar, second) that sync the score of a notes source with the audio."""
        return self.score_dir / f"{source}.sync.json"

    @property
    def analysis_dir(self) -> Path:
        return self.transcription_dir / ANALYSIS_DIR_NAME

    @property
    def chords_file(self) -> Path:
        """Chords read from the audio with Chordino (docs/formats.md)."""
        return self.analysis_dir / "chords.json"

    @property
    def beats_file(self) -> Path:
        """Beats and downbeats of the audio, the one beat source of the metronome and the score (docs/formats.md)."""
        return self.analysis_dir / BEATS_FILE_NAME

    @property
    def structure_file(self) -> Path:
        """Song sections (intro, verse, chorus...) with the user's edits (docs/formats.md)."""
        return self.analysis_dir / "structure.json"

    @property
    def stems_dir(self) -> Path:
        return self.transcription_dir / "stems"

    @property
    def stems_manifest_file(self) -> Path:
        """Manifest of the instrument separation: models, files, levels and times (docs/formats.md)."""
        return self.stems_dir / "stems.json"

    def stem_file(self, stem: str) -> Path:
        return self.stems_dir / f"{stem}.flac"

    @property
    def curation_file(self) -> Path:
        """Curation of "other" (manifest v2, docs/formats.md); its presence says separate-others finished."""
        return self.stems_dir / "curation.json"

    def notes_file(self, source: str) -> Path:
        return self.midi_dir / f"{source}.notes.json"

    def midi_file(self, source: str) -> Path:
        return self.midi_dir / f"{source}.mid"

    def hands_file(self, source: str) -> Path:
        return self.midi_dir / f"{source}.hands.json"

    def score_report_file(self, source: str) -> Path:
        """Report of a score import (tempo and reading quality): docs/formats.md."""
        return self.score_dir / f"{source}.report.json"


def parse_work_document(text: str, path: Path) -> dict:
    """work.json from its text. Raises CodedError (WORK_FILE_UNREADABLE) if it is not JSON or not an object, so a
    broken file is reported with its path instead of failing later at whatever key access it reaches first."""
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise CodedError(WORK_FILE_UNREADABLE, str(error), path=str(path)) from error
    if not isinstance(document, dict):
        raise CodedError(WORK_FILE_UNREADABLE, f"not an object: {type(document).__name__}", path=str(path))
    return document


def read_work_document(paths: WorkPaths) -> dict:
    """work.json as a dictionary; empty while the work has none yet (fetch writes it last). Raises CodedError
    (WORK_FILE_UNREADABLE) if it exists but cannot be read or is not a JSON object."""
    try:
        text = paths.work_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as error:
        raise CodedError(WORK_FILE_UNREADABLE, str(error), path=str(paths.work_file)) from error
    return parse_work_document(text, paths.work_file)


def require_work_document(paths: WorkPaths) -> dict:
    """work.json of a work that must exist: raises CodedError ("work-file-missing") without it."""
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    return read_work_document(paths)


def update_work_document(paths: WorkPaths, change: Callable[[dict], None], is_creation_allowed: bool = False) -> dict:
    """Reads work.json under its lock, applies `change` and writes it back atomically, so a change another process
    made in between is never lost. Returns the written document. Raises CodedError if the work has no work.json
    (unless `is_creation_allowed`: `change` then starts from an empty document) or if it is unreadable."""
    with file_lock(paths.work_file):
        document = read_work_document(paths) if is_creation_allowed else require_work_document(paths)
        change(document)
        write_json_atomically(paths.work_file, document)
    return document


def fold_pending_mode(paths: WorkPaths) -> None:
    """Moves the pending mode into work.json if both exist. Fetch calls it after writing work.json and detection
    after leaving the pending file (if work.json appeared in between, neither loses the mode)."""
    if not paths.work_file.is_file() or not paths.pending_mode_file.is_file():
        return
    payload = json.loads(paths.pending_mode_file.read_text(encoding="utf-8"))
    update_work_document(paths, lambda document: document.update(mode=payload))
    paths.pending_mode_file.unlink(missing_ok=True)


def load_work(root: str | Path) -> tuple[WorkPaths, dict]:
    """The paths and the work.json of an existing work, migrated first if it still has the legacy Spanish names;
    raises CodedError if it is missing or unreadable."""
    paths = WorkPaths(Path(root).expanduser().resolve())
    migrate_legacy_layout(paths.root)
    return paths, require_work_document(paths)


def relative_work_path(root: Path, path: Path) -> str:
    """How a JSON file of the work stores `path`: relative to the work folder and with forward slashes, so the work
    reads the same on every system (a package made on Windows opens on Linux)."""
    return Path(path).relative_to(root).as_posix()


def resolve_work_path(root: Path, stored: str) -> Path:
    """The file a JSON of the work points to with a path relative to its folder. It tolerates what other versions or
    systems wrote: backslashes and the legacy `Transcripcion/` prefix (a work that could not be migrated)."""
    relative = stored.replace("\\", "/")
    legacy_prefix = f"{LEGACY_TRANSCRIPTION_DIR_NAME}/"
    if relative.startswith(legacy_prefix):
        relative = f"{TRANSCRIPTION_DIR_NAME}/{relative.removeprefix(legacy_prefix)}"
    return Path(root) / relative


def has_legacy_layout(root: Path) -> bool:
    """The work still has a name of the legacy layout: `Transcripcion/`, `obra.json`, or a path inside `Transcripcion/`
    in work.json or tracks.json (a work migrated by a version that only renamed the folder). Only those 2 files are
    read: they are small and the migration rewrites them last (docs/formats.md, "Migration of the legacy names")."""
    if (root / LEGACY_TRANSCRIPTION_DIR_NAME).is_dir():
        return True
    paths = WorkPaths(root)
    if (paths.transcription_dir / LEGACY_WORK_FILE_NAME).is_file():
        return True
    return any(_has_legacy_paths(path) for path in (paths.work_file, paths.tracks_manifest_file))


def _has_legacy_paths(path: Path) -> bool:
    try:
        return f'"{LEGACY_TRANSCRIPTION_DIR_NAME}/' in path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False


def migrate_legacy_layout(root: Path) -> bool:
    """Renames the legacy Spanish names of a work folder to the current ones (`Transcripcion/` to `Transcription/`,
    `obra.json` to `work.json`, also inside its backups) and rewrites every path inside `Transcripcion/` that any JSON
    of the work keeps. Returns whether anything changed. Every step is atomic and the function can run again after an
    interruption: the folder is renamed in one move, each JSON is written whole, and work.json and tracks.json, the
    files `has_legacy_layout` looks at, are rewritten last. Raises OSError if the folder cannot be renamed or written
    (a read-only library), and CodedError if a JSON of the work cannot be parsed."""
    if not has_legacy_layout(root):
        return False
    legacy_dir = root / LEGACY_TRANSCRIPTION_DIR_NAME
    paths = WorkPaths(root)
    if legacy_dir.is_dir():
        if paths.transcription_dir.exists():
            raise CodedError("work-layout-conflict", path=str(root))
        os.rename(legacy_dir, paths.transcription_dir)
    _migrate_backup_layouts(paths.backups_dir)
    legacy_file = paths.transcription_dir / LEGACY_WORK_FILE_NAME
    last = (paths.tracks_manifest_file, legacy_file, paths.work_file)
    for path in sorted(paths.transcription_dir.rglob("*.json")):
        if path not in last and not path.name.startswith("."):
            _rewrite_legacy_paths(path)
    if paths.tracks_manifest_file.is_file():
        with file_lock(paths.tracks_manifest_file):
            _rewrite_legacy_paths(paths.tracks_manifest_file)
    with file_lock(paths.work_file):
        if legacy_file.is_file():
            _rewrite_legacy_paths(legacy_file)
            if paths.work_file.exists():
                legacy_file.unlink()
            else:
                os.replace(legacy_file, paths.work_file)
        _rewrite_legacy_paths(paths.work_file)
    paths.transcription_dir.joinpath(f".{LEGACY_WORK_FILE_NAME}.lock").unlink(missing_ok=True)
    logger.info("Migrated the work %s to the current folder and file names", root)
    return True


def _migrate_backup_layouts(backups_dir: Path) -> None:
    """Gives each backup the current names too: a backup copies its files with their paths relative to the work, so
    one made before the migration has its own `Transcripcion/` and `obra.json`."""
    if not backups_dir.is_dir():
        return
    for backup in sorted(path for path in backups_dir.iterdir() if path.is_dir()):
        legacy_dir = backup / LEGACY_TRANSCRIPTION_DIR_NAME
        current_dir = backup / TRANSCRIPTION_DIR_NAME
        if legacy_dir.is_dir() and not current_dir.exists():
            os.rename(legacy_dir, current_dir)
        legacy_file = current_dir / LEGACY_WORK_FILE_NAME
        if legacy_file.is_file() and not (current_dir / WORK_FILE_NAME).exists():
            os.replace(legacy_file, current_dir / WORK_FILE_NAME)


def _rewrite_legacy_paths(path: Path) -> None:
    """Rewrites a JSON of the work with every path inside `Transcripcion/` pointing inside `Transcription/`; a file
    without the legacy name is not parsed nor written."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    if LEGACY_TRANSCRIPTION_DIR_NAME not in text:
        return
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise CodedError(WORK_FILE_UNREADABLE, str(error), path=str(path)) from error
    migrated = _without_legacy_paths(document)
    if migrated != document:
        write_json_atomically(path, migrated)


def _without_legacy_paths(value: object) -> object:
    """The JSON value with every string that is a path inside `Transcripcion/` (relative to the work) pointing inside
    `Transcription/`, at any depth."""
    if isinstance(value, dict):
        return {key: _without_legacy_paths(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_legacy_paths(item) for item in value]
    prefix = f"{LEGACY_TRANSCRIPTION_DIR_NAME}/"
    if isinstance(value, str) and value.startswith(prefix):
        return f"{TRANSCRIPTION_DIR_NAME}/{value.removeprefix(prefix)}"
    return value


def declared_proxy(document: dict) -> Path | None:
    """The editing proxy work.json declares (all-intra, instant frame steps), if the file exists."""
    declared = document.get("proxy")
    return Path(declared) if declared and Path(declared).is_file() else None


def playback_video(paths: WorkPaths, document: dict) -> Path | None:
    """The video of the work: the proxy if it exists, otherwise the original. None for an audio or MIDI work (work.json
    "kind" says so, no probing) or when neither file is there."""
    if work_kind(document) != MediaKind.VIDEO:
        return None
    proxy = declared_proxy(document)
    if proxy is not None:
        return proxy
    declared_original = document.get("original")
    original = resolve_work_path(paths.root, declared_original) if declared_original else paths.find_original()
    return original if original is not None and original.is_file() else None
