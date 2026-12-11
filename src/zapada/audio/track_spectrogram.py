"""The spectrogram of one separated track, computed on request (docs/formats.md, "analysis/tracks/<track>/cqt.json").

The work's spectrogram (the `analyze` step) is that of the mix. The person can ask for the one of a single track from
the piano viewer; the `analyze-track` step computes it with the same CQT and tiles and stores it per track, with the
audio file it came from. It is reused while that file keeps its size and date: separating or curating again rewrites
the track and the old spectrogram stops counting. The computation itself lives in `analyze_track`, so the app reads
the state of a track without loading the CQT."""
from __future__ import annotations

import json
import logging
from enum import Enum
from pathlib import Path

from zapada.audio.mix_proxy import mix_source_paths
from zapada.audio.track_peaks import source_stamp
from zapada.audio.track_tree import TrackNode, build_track_tree, walk
from zapada.separation.curated_tracks import read_curated_tracks
from zapada.separation.stems import read_manifest_or_none
from zapada.transcription.section_split import line_files, section_lines_of
from zapada.transcription.track_notes import UNIT_SEPARATOR, read_tracks_manifest
from zapada.works.stages import TRACK_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

TRACKS_FOLDER = "tracks"
INDEX_FILE_NAME = "cqt.json"
STAMP_KEYS = ("source", "source_size", "source_mtime_ns")


class TrackSpectrogramStatus(Enum):
    READY = "ready"
    MISSING = "missing"
    OUTDATED = "outdated"
    NO_AUDIO = "no-audio"


def track_spectrogram_dir(paths: WorkPaths, track: str) -> Path:
    """`analysis/tracks/<track>/`, with the slash of a curated unit as a hyphen (like the peaks of the multitrack)."""
    return paths.analysis_dir / TRACKS_FOLDER / track.replace(UNIT_SEPARATOR, "-")


def track_audio_files(paths: WorkPaths) -> dict[str, Path]:
    """The audio file of every track the mixer plays (separated tracks, curated units and section lines) that is on
    disk. Raises CodedError if tracks.json or curation.json are broken."""
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return {}
    curated = read_curated_tracks(paths.curation_file)
    sources = mix_source_paths(paths, manifest, curated, line_files(read_tracks_manifest(paths)))
    return {track: Path(file) for track, file in sources.items()}


def spectrogram_tracks(paths: WorkPaths) -> tuple[TrackNode, ...]:
    """The tracks whose spectrogram can be asked for, in the order and with the nesting of the Tracks panel: every
    track of its tree that has its own audio file (a drum kit split into pieces keeps its whole track too)."""
    files = track_audio_files(paths)
    if not files:
        return ()
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    lines, _dirty = section_lines_of(read_tracks_manifest(paths))
    tree = build_track_tree(manifest, curated=read_curated_tracks(paths.curation_file), lines=lines)
    return tuple(node for node in walk(tree) if node.id in files)


def read_index(directory: Path) -> dict | None:
    """The cqt.json of a track, or None if it is missing; a broken one is logged and counts as missing (it is a
    cache: computing it again replaces it)."""
    index = directory / INDEX_FILE_NAME
    if not index.is_file():
        return None
    try:
        document = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        logger.warning("Unreadable track spectrogram %s, it will be computed again: %s", index, error)
        return None
    return document if isinstance(document, dict) else None


def is_index_current(document: dict | None, stamp: dict) -> bool:
    """Whether a track's cqt.json was computed from that exact audio file (same path, size and date)."""
    return document is not None and all(document.get(key) == stamp[key] for key in STAMP_KEYS)


def track_spectrogram_status(paths: WorkPaths, track: str,
                             audio_files: dict[str, Path] | None = None) -> TrackSpectrogramStatus:
    """Whether the spectrogram of `track` is ready to show, missing, made from audio that changed since, or impossible
    (the track has no audio file in this work). `audio_files` is what `track_audio_files` already read."""
    audio_file = (track_audio_files(paths) if audio_files is None else audio_files).get(track)
    if audio_file is None or not audio_file.is_file():
        return TrackSpectrogramStatus.NO_AUDIO
    document = read_index(track_spectrogram_dir(paths, track))
    if document is None:
        return TrackSpectrogramStatus.MISSING
    if not is_index_current(document, source_stamp(paths, audio_file)):
        return TrackSpectrogramStatus.OUTDATED
    return TrackSpectrogramStatus.READY


def build_arguments(work_root: Path, track: str) -> list[str]:
    """The CLI arguments of the step for one track."""
    return [TRACK_ANALYSIS_STAGE, str(work_root), "--track", track]
