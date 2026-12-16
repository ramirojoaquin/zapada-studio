"""Writes latest.json, the release description the installed app (zapada.runtime.updates) and the one-line installers
read: the version, the release page and, per system, the installer's URL, sha256 and size. Each installer goes on its
own line so the installers can read it with grep and sed.

    python scripts/write-latest-json.py <output> --version 1.2.0 --asset linux-x86_64=<file> [--asset ...]
        [--notes-file notes.md]

The notes (what changed, from CHANGELOG.md) go in the `notes` field, and the translated ones of the version
(`release-notes/<version>/<code>.md`) in `notes_by_language`; the signature of latest.json covers them like the rest and
the app shows the ones of its interface language before installing. Without the file of every language the command
fails and writes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_DIR / "src"))

from zapada import project
from zapada.runtime import release_notes

CHUNK_BYTES = 1 << 20


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def describe(version: str, assets: dict[str, Path], notes: str = "",
             notes_by_language: dict[str, str] | None = None) -> str:
    tag = f"v{version}"
    lines = [f'  "{key}": ' + json.dumps({"key": key, "url": f"{project.RELEASES_URL}/download/{tag}/{path.name}",
                                         "sha256": file_sha256(path), "size": path.stat().st_size})
             for key, path in sorted(assets.items())]
    return ("{\n" + f'"version": {json.dumps(version)},\n"page": {json.dumps(f"{project.RELEASES_URL}/tag/{tag}")},\n'
            + f'"notes": {json.dumps(notes)},\n"notes_by_language": {json.dumps(notes_by_language or {})},\n'
            + '"assets": {\n' + ",\n".join(lines) + "\n}\n}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--asset", action="append", default=[], metavar="KEY=FILE")
    parser.add_argument("--notes-file", type=Path)
    arguments = parser.parse_args()
    tag = arguments.version if arguments.version.startswith("v") else f"v{arguments.version}"
    mismatches = [*project.find_release_mismatches(tag), *release_notes.find_release_notes_problems(tag)]
    if mismatches:
        print("latest.json was not written: " + "; ".join(mismatches), file=sys.stderr)
        return 1
    assets = {key: Path(file) for key, file in (asset.split("=", 1) for asset in arguments.asset)}
    notes = arguments.notes_file.read_text(encoding="utf-8").strip() if arguments.notes_file else ""
    text = describe(tag.removeprefix("v"), assets, notes, release_notes.read_release_notes(tag))
    json.loads(text)
    arguments.output.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
