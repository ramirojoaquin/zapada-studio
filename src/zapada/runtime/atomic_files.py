"""Atomic file writes: the content is complete on disk before the final name exists, so a crash or a concurrent
reader never sees a half-written file.

The temporary file has a unique name in the same folder (two processes writing the same file never share it) and is
removed if anything fails. Standard library only: engines and the app import it."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_FILE_MODE = 0o644


def write_text_atomically(path: Path, text: str) -> None:
    """Writes `text` to `path` through a temporary file in the same folder, creating the folder if needed. The file
    keeps the mode of the one it replaces (a new file gets the usual 0644, not the 0600 of `mkstemp`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else DEFAULT_FILE_MODE
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def write_json_atomically(path: Path, payload: Any, *, default: Any = None) -> None:
    """Writes `payload` as indented UTF-8 JSON with a final newline (see `write_text_atomically`)."""
    write_text_atomically(path, json.dumps(payload, indent=2, ensure_ascii=False, default=default) + "\n")
