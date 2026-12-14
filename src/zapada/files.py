"""Atomic file writes and inter-process locks for the files Zapada keeps (contract in docs/formats.md, "Writes").

Every writer goes through a temporary next to the target, `.<name>.<random>.part<extension>` (the extension of the
target, so a tool that picks the format from it still can), renamed over the target only once it is complete: a reader
sees the previous file or the new one, never half of one, and two processes writing the same file never share a
temporary. A read-modify-write of a file that several processes update (work.json, midi/tracks.json) also holds
`file_lock`, so neither loses the other's change.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from filelock import FileLock

PARTIAL_MARKER = ".part"
# On Windows a file that another handle holds without delete sharing for a moment (an antivirus scanning the file just
# written, the file watcher reading it after a change) cannot be replaced until it is let go: the rename is retried
# for this long before the error propagates.
REPLACE_RETRY_SECONDS = 2.0
REPLACE_RETRY_INTERVAL_SECONDS = 0.05
LOCK_SUFFIX = ".lock"
PARTIAL_FILE_PATTERN = re.compile(rf"\..+{re.escape(PARTIAL_MARKER)}(\.[^.]+)?")


def is_partial_file(name: str) -> bool:
    """A temporary of an atomic write, left behind by an interrupted one or still being written."""
    return PARTIAL_FILE_PATTERN.fullmatch(name) is not None


def is_lock_file(name: str) -> bool:
    return name.startswith(".") and name.endswith(LOCK_SUFFIX)


def partial_path(path: Path) -> Path:
    """A fresh temporary name next to `path`, `.<name>.<random>.part<extension>`, for a writer that renames it over
    `path` once complete."""
    return path.with_name(f".{path.name}.{secrets.token_hex(4)}{PARTIAL_MARKER}{path.suffix}")


@contextmanager
def atomic_destination(path: Path) -> Iterator[Path]:
    """A temporary path next to `path` for a writer that needs a file name (a zip, an external tool). When the block
    ends normally the temporary replaces `path`; when it raises, the temporary is removed and the error propagates.
    The folder of `path` is created if missing, and a replaced file keeps its permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = partial_path(path)
    try:
        yield temporary
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        replace_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def replace_file(source: Path, target: Path) -> None:
    """Renames `source` over `target` (os.replace), retrying on Windows while another handle briefly holds
    `target`."""
    deadline = time.monotonic() + REPLACE_RETRY_SECONDS
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= deadline:
                raise
            time.sleep(REPLACE_RETRY_INTERVAL_SECONDS)


def write_text_atomically(path: Path, text: str) -> None:
    """Writes UTF-8 text to `path`, flushed to disk before the rename so a crash right after cannot leave it empty."""
    with atomic_destination(path) as temporary, temporary.open("x", encoding="utf-8") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def write_json_atomically(path: Path, payload: object, indent: int | None = 2, *, default: Any = None) -> None:
    """Writes `payload` as JSON (non-ASCII text kept as is) with a final newline; `default` converts the values JSON
    cannot encode, as in `json.dumps`."""
    write_text_atomically(path, json.dumps(payload, indent=indent, ensure_ascii=False, default=default) + "\n")


def file_lock(path: Path) -> FileLock:
    """The inter-process lock for a read-modify-write of `path`: a hidden `.<name>.lock` next to it. Locks are not
    reentrant across instances: a holder must not take the lock of the same file again."""
    return FileLock(path.with_name(f".{path.name}{LOCK_SUFFIX}"))
