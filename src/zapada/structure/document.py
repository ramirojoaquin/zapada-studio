"""The analysis/structure.json document (contract in docs/formats.md): the song's sections."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_text_atomically

STRUCTURE_VERSION = 1
ENGINE_NAME = "zapada-self-similarity"
REPLACE_EDITED_ARGUMENT = "--replace-edited"


@dataclass(frozen=True)
class Section:
    """A section: `label` is an id from `labeling.LABELS` or a free name set by hand; `group` is the letter of its music
    (A, B...) and `number`, its occurrence among those with the same name (verse 1, verse 2...; 0 if unique)."""

    start: float
    end: float
    label: str
    group: str
    number: int


@dataclass
class StructureDocument:
    is_edited: bool = False
    sections: list[Section] = field(default_factory=list)


def group_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def number_sections(sections: list[Section]) -> list[Section]:
    """Recomputes `number`: the occurrence of each name, from 1; 0 if the name appears only once."""
    totals = Counter(section.label for section in sections)
    seen: Counter[str] = Counter()
    numbered = []
    for section in sections:
        seen[section.label] += 1
        numbered.append(replace(section, number=seen[section.label] if totals[section.label] > 1 else 0))
    return numbered


def is_structure_edited(path: Path) -> bool:
    """Whether the user corrected the sections by hand: redoing them would overwrite that. An unreadable file is not
    protected."""
    try:
        return path.is_file() and json.loads(path.read_text(encoding="utf-8")).get("is_edited") is True
    except (OSError, ValueError, AttributeError):
        return False


def ensure_edited_structure_can_be_replaced(path: Path, is_replacing_allowed: bool) -> None:
    if not is_replacing_allowed and is_structure_edited(path):
        raise CodedError("structure-edited-protected", path=str(path))


def write_structure_file(path: Path, document: StructureDocument) -> None:
    payload = {
        "version": STRUCTURE_VERSION,
        "engine": ENGINE_NAME,
        "is_edited": document.is_edited,
        "sections": [{"start": round(section.start, 3), "end": round(section.end, 3), "label": section.label,
                      "group": section.group, "number": section.number} for section in document.sections],
    }
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def read_structure_file(path: Path) -> StructureDocument:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != STRUCTURE_VERSION:
            raise CodedError("structure-unreadable", f"version {payload.get('version')}", path=str(path))
        sections = [Section(float(entry["start"]), float(entry["end"]), str(entry["label"]), str(entry["group"]),
                            int(entry["number"])) for entry in payload["sections"]]
        return StructureDocument(payload.get("is_edited") is True, sections)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("structure-unreadable", str(error), path=str(path)) from error
