"""Writes the notes of one release: the section `## [<version>]` of CHANGELOG.md, without its heading.

    python scripts/extract-release-notes.py <version> [--changelog CHANGELOG.md] [--output notes.md]

The release workflow uses it for the body of the GitHub release and for the `notes` of latest.json. It exits with an
error when the version has no section or the section is empty, so a release cannot be published without its notes.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
HEADING_PATTERN = re.compile(r"^## \[(?P<version>[^\]]+)\]")


class NotesError(Exception):
    """The changelog has no usable section for the version."""


def extract_notes(changelog: str, version: str) -> str:
    """The text between the heading of `version` and the next `## ` heading, trimmed. Raises NotesError if there is no
    such section or it is empty."""
    version = version.removeprefix("v")
    lines = changelog.splitlines()
    start = next((index for index, line in enumerate(lines)
                  if (match := HEADING_PATTERN.match(line)) and match["version"] == version), None)
    if start is None:
        raise NotesError(f"CHANGELOG.md has no section '## [{version}]'")
    end = next((index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")), len(lines))
    notes = "\n".join(lines[start + 1:end]).strip()
    if not notes:
        raise NotesError(f"The section '## [{version}]' of CHANGELOG.md is empty")
    return notes + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version")
    parser.add_argument("--changelog", type=Path, default=REPOSITORY_DIR / "CHANGELOG.md")
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    try:
        notes = extract_notes(arguments.changelog.read_text(encoding="utf-8"), arguments.version)
    except (NotesError, OSError) as error:
        print(f"No release notes: {error}", file=sys.stderr)
        return 1
    if arguments.output is None:
        sys.stdout.write(notes)
    else:
        arguments.output.write_text(notes, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
