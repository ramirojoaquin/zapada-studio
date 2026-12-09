"""El documento analysis/structure.json (contrato en docs/formats.md): las secciones de la canción."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from zapada.errors import CodedError
from zapada.transcription.notes_io import write_text_atomically

STRUCTURE_VERSION = 1
ENGINE_NAME = "zapada-self-similarity"
REPLACE_EDITED_ARGUMENT = "--replace-edited"


@dataclass(frozen=True)
class Section:
    """Una sección: `label` es un id de `labeling.LABELS` o un nombre libre puesto a mano; `group` es la letra de su
    música (A, B...) y `number`, su aparición entre las del mismo nombre (estrofa 1, estrofa 2...; 0 si es única)."""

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
    """Rehace `number`: la aparición de cada nombre, de 1; 0 si el nombre aparece una sola vez."""
    totals = Counter(section.label for section in sections)
    seen: Counter[str] = Counter()
    numbered = []
    for section in sections:
        seen[section.label] += 1
        numbered.append(replace(section, number=seen[section.label] if totals[section.label] > 1 else 0))
    return numbered


def is_structure_edited(path: Path) -> bool:
    """Si el usuario corrigió las secciones a mano: rehacerlas las pisaría. Un archivo ilegible no está protegido."""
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
            raise CodedError("structure-unreadable", f"versión {payload.get('version')}", path=str(path))
        sections = [Section(float(entry["start"]), float(entry["end"]), str(entry["label"]), str(entry["group"]),
                            int(entry["number"])) for entry in payload["sections"]]
        return StructureDocument(payload.get("is_edited") is True, sections)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("structure-unreadable", str(error), path=str(path)) from error
