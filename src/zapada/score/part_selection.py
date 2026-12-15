"""A MusicXML score reduced to some of its parts: what the viewer engraves for one instrument and what the score export
writes as the sheet of each part."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError


def select_parts(musicxml: Path, indices: tuple[int, ...]) -> bytes:
    """The MusicXML with only the parts at those indexes (0 is the first `<part>`). A piano brace is kept only if
    both of its staves remain."""
    tree = ElementTree.parse(musicxml)
    root = tree.getroot()
    parts = root.findall("part")
    keep = {parts[index].get("id") for index in indices if index < len(parts)}
    part_list = root.find("part-list")
    for part in parts:
        if part.get("id") not in keep:
            root.remove(part)
    for entry in list(part_list):
        if (entry.tag == "score-part" and entry.get("id") not in keep) or (entry.tag == "part-group" and len(keep) < 2):
            part_list.remove(entry)
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


@dataclass(frozen=True)
class ScorePartRow:
    """A row of `score/<source>.parts.json`: the track of an instrument of the full score, its name and the indexes of
    its `<part>` elements in the MusicXML (a keyboard carries two)."""

    track: str
    name: str
    indices: tuple[int, ...]


def read_score_part_rows(parts_file: Path) -> list[ScorePartRow]:
    """The rows of parts.json; empty if there is no file. An unreadable file is a `score-parts-unreadable` error."""
    if not parts_file.is_file():
        return []
    try:
        rows = json.loads(parts_file.read_text(encoding="utf-8")).get("parts", [])
        return [ScorePartRow(str(row["track"]), str(row.get("name") or row["track"]),
                             tuple(int(index) for index in row.get("parts", ()))) for row in rows]
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise CodedError("score-parts-unreadable", str(error), path=str(parts_file)) from error


def indices_of_tracks(rows: list[ScorePartRow], tracks: tuple[str, ...]) -> dict[str, ScorePartRow]:
    """The row of each track asked for, in the order asked; a track the score does not carry is a
    `score-export-part-missing` error."""
    by_track = {row.track: row for row in rows}
    missing = next((track for track in tracks if track not in by_track), None)
    if missing is not None:
        raise CodedError("score-export-part-missing", track=missing)
    return {track: by_track[track] for track in tracks}
