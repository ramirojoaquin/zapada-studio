"""The temporary folder of a step: the system's one when it has room, the app's own on disk when it does not.

The tools a step runs (ffmpeg through pydub in the separation engine) write whole audio files in the system temporary
folder (/tmp on Linux), which is often RAM-backed and small or has a quota per user: when it is full the step fails
with "Disk quota exceeded". The queue asks `has_room` before starting a step; when there is none, the step gets a
subfolder of the `temp` location (`create_step_folder`) through TMPDIR, TEMP and TMP, inherited by every process it
starts, and removes it when the step ends. Without Qt.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

import psutil

from zapada.errors import DISK_FULL_ERRNOS
from zapada.runtime import locations

logger = logging.getLogger(__name__)

FOLDER_PREFIX = "step-"
TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP")
AUDIO_FILE_NAME = "audio.wav"
# What a step writes in the temporary folder is a few times the work's audio (decoded copies and encoded tracks).
AUDIO_SIZE_FACTOR = 4
MINIMUM_FREE_BYTES = 2 * 1024**3
PROBE_BYTES = 32 * 1024**2
PROBE_CHUNK_BYTES = 1024**2
STALE_SECONDS = 3 * 3600


def needed_bytes(work_root: Path | None) -> int:
    """The free space a step of the work needs in the temporary folder."""
    audio_size = 0
    if work_root is not None:
        try:
            audio_size = (work_root / AUDIO_FILE_NAME).stat().st_size
        except OSError:
            audio_size = 0
    return max(MINIMUM_FREE_BYTES, AUDIO_SIZE_FACTOR * audio_size)


def probe_writing(folder: Path) -> OSError | None:
    """Writes and deletes a file of PROBE_BYTES in the folder; the error that stopped it, if any. A per-user quota
    shows only when writing."""
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix="zapada-probe-") as probe:
            chunk = b"\0" * PROBE_CHUNK_BYTES
            for _ in range(PROBE_BYTES // PROBE_CHUNK_BYTES):
                probe.write(chunk)
            probe.flush()
    except OSError as error:
        return error
    return None


def shortage(needed: int, folder: Path | None = None) -> str:
    """Why the system's temporary folder cannot take a step that needs `needed` bytes, or "" when it can."""
    folder = folder or Path(tempfile.gettempdir())
    try:
        free = shutil.disk_usage(folder).free
    except OSError as error:
        return f"cannot read the free space of {folder}: {error}"
    if free < needed:
        return f"{folder} has {free // 1024**2} MB free and the step may need {needed // 1024**2} MB"
    error = probe_writing(folder)
    if error is None:
        return ""
    if error.errno in DISK_FULL_ERRNOS:
        return f"{folder} refused a write of {PROBE_BYTES // 1024**2} MB: {error.strerror}"
    return f"cannot write in {folder}: {error}"


def create_step_folder(environ: Mapping[str, str] | None = None) -> Path:
    """A new empty folder for one step in the `temp` location, named after the app's process (see `remove_stale`)."""
    base = locations.temp_dir(environ)
    base.mkdir(parents=True, exist_ok=True)
    remove_stale(environ)
    return Path(tempfile.mkdtemp(prefix=f"{FOLDER_PREFIX}{os.getpid()}-", dir=base))


def step_environment(folder: Path) -> dict[str, str]:
    """The variables that make every process of the step write its temporary files in `folder`."""
    return {name: str(folder) for name in TEMP_VARIABLES}


def remove_step_folder(folder: Path) -> None:
    """Removes the folder and what the step left in it."""
    shutil.rmtree(folder, onexc=lambda _function, path, error: logger.warning(
        "Could not remove the temporary file %s of a step: %s", path, error))


def remove_stale(environ: Mapping[str, str] | None = None, now: float | None = None) -> None:
    """Removes the folders older than STALE_SECONDS whose app process is gone (it died before cleaning up)."""
    base = locations.temp_dir(environ)
    if not base.is_dir():
        return
    limit = (time.time() if now is None else now) - STALE_SECONDS
    for folder in base.glob(f"{FOLDER_PREFIX}*"):
        owner = folder.name.removeprefix(FOLDER_PREFIX).partition("-")[0]
        try:
            is_old = folder.stat().st_mtime < limit
        except OSError:
            continue
        if is_old and owner.isdigit() and not psutil.pid_exists(int(owner)):
            remove_step_folder(folder)
