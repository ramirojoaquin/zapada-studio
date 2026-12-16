"""Format versions of the files the pipeline steps write into a work folder (docs/formats.md, "Format versions").

Each file a step writes carries `"version"`, its format. A reader accepts only the current one: there is no migration of
older formats. A file of another version is an outdated output, never a dead end: the pipeline marks the step that
writes it as outdated (`zapada.works.pipeline`), the Reprocess notice offers it, and the step writes it again from its
inputs (an old file it would read only to keep the user's decisions counts as missing). A reader that meets one raises
`outdated_format_error`, whose message asks to reprocess the work without showing the file or its version, which go to
the log.

Standard library only, like `zapada.errors`: the state of the steps reads these versions and must stay light.
"""
from __future__ import annotations

import functools
import json
import logging
from pathlib import Path

from zapada.errors import CodedError, ErrorInfo

LOGGER = logging.getLogger(__name__)

# The error code of a file written by an older (or newer) format of Zapada Studio.
OUTDATED_FORMAT = "outdated-format"

STEMS_MANIFEST_VERSION = 1      # stems/stems.json
# stems/curation.json. Builds before 0.3.0 (which restarted every format at 1) wrote curation.json as versions 2 and
# 3, so its formats stay above every value ever written. 5: the units are a tree nested by the taxonomy, whose split
# is decided on reading (zapada.separation.grouping).
CURATION_VERSION = 5
NOTES_VERSION = 1               # midi/<source>.notes.json
TRACKS_MANIFEST_VERSION = 1     # midi/tracks.json
CANDIDATES_VERSION = 1          # midi/track-<track>.<engine>.candidates.json
SPECTROGRAM_VERSION = 1         # analysis/cqt.json and analysis/tracks/<track>/cqt.json
BEATS_VERSION = 1               # analysis/beats.json
LYRICS_FORMAT_VERSION = 1       # lyrics/lyrics.json
CHORDS_VERSION = 2              # analysis/chords.json
STRUCTURE_VERSION = 1           # analysis/structure.json
SUNG_LYRICS_VERSION = 1         # singing/<track>.json
PERCUSSION_TRACKS_VERSION = 2   # stems/percussion.json


def outdated_format_error(path: Path, found: object) -> CodedError:
    """The error of a reader that met `path` with format `found` instead of the current one."""
    return CodedError(OUTDATED_FORMAT, path=str(path), version=str(found))


def is_outdated_format(error: CodedError | ErrorInfo) -> bool:
    """Whether the error says a file is of another format (as raised, or as it travels to the interface)."""
    info = error.info if isinstance(error, CodedError) else error
    return info.code == OUTDATED_FORMAT


def declares_other_version(payload: object, version: int) -> bool:
    """Whether `payload` is an object that declares a format version other than `version`. Every writer stores its
    version, so content without one is broken rather than old: its reader says what is wrong with it."""
    return isinstance(payload, dict) and "version" in payload and payload["version"] != version


def check_format(payload: object, version: int, path: Path) -> None:
    """Raises `outdated_format_error` if `payload` declares a format version other than `version`."""
    if declares_other_version(payload, version):
        raise outdated_format_error(path, payload["version"])


@functools.lru_cache(maxsize=1024)
def _is_cached_outdated(path: str, version: int, _modified_ns: int, _size: int) -> bool:
    """`is_format_outdated` of one file; the date and size in the key make a rewritten file read again."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        LOGGER.debug("No format version in %s: %s", path, error)
        return False
    return declares_other_version(payload, version)


def is_format_outdated(path: Path, version: int) -> bool:
    """Whether `path` exists and declares a format version other than `version` (`declares_other_version`); a file
    that is not JSON is broken, not outdated."""
    try:
        status = path.stat()
    except OSError:
        return False
    return _is_cached_outdated(str(path), version, status.st_mtime_ns, status.st_size)
