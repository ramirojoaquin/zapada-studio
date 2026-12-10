"""A work folder with a valid obra.json for tests, built like the import builds it (fetch.build_work_document), so a
change to the obra.json contract is made in one place."""
from __future__ import annotations

from pathlib import Path

from zapada.files import write_json_atomically
from zapada.works.fetch import build_work_document
from zapada.works.media import MediaKind
from zapada.works.work import WorkPaths

DEFAULT_PROBE = {"duration": 10.0, "fps": 0.0, "width": 0, "height": 0}


def create_work(root: Path, kind: MediaKind = MediaKind.AUDIO, **fields) -> WorkPaths:
    """A work at `root` with its Transcripcion folder and obra.json; `fields` replace or add keys of the document."""
    paths = WorkPaths(Path(root))
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    original = "Video/original.flac" if kind == MediaKind.AUDIO else "Video/original.mkv"
    document = build_work_document(paths.root.name, paths.root.name, "", "", DEFAULT_PROBE, None, kind=kind,
                                   original=original)
    write_json_atomically(paths.work_file, {**document, **fields})
    return paths
