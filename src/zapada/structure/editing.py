"""Manual corrections of the sections (rename, move a boundary): pure functions over the document."""
from __future__ import annotations

from dataclasses import replace

from zapada.structure.document import StructureDocument, number_sections

MIN_SECTION_SECONDS = 2.0


def rename_section(document: StructureDocument, index: int, label: str) -> StructureDocument:
    """Renames section `index`. An empty name or a section that does not exist leave the document unchanged."""
    name = label.strip()
    if not name or not 0 <= index < len(document.sections):
        return document
    sections = list(document.sections)
    sections[index] = replace(sections[index], label=name)
    return StructureDocument(True, number_sections(sections))


def move_boundary(document: StructureDocument, index: int, seconds: float) -> StructureDocument:
    """Moves the boundary between section `index` and the next one to `seconds`, leaving neither of the 2 shorter than
    MIN_SECTION_SECONDS. A boundary that does not exist, or a move that does not fit, leaves the document unchanged."""
    sections = document.sections
    if not 0 <= index < len(sections) - 1:
        return document
    before, after = sections[index], sections[index + 1]
    if not before.start + MIN_SECTION_SECONDS <= seconds <= after.end - MIN_SECTION_SECONDS:
        return document
    moved = list(sections)
    moved[index] = replace(before, end=seconds)
    moved[index + 1] = replace(after, start=seconds)
    return StructureDocument(True, moved)


def section_at(document: StructureDocument, seconds: float) -> int | None:
    """Index of the section that contains `seconds`, or None between sections. Public API of the structure model,
    kept next to the edits that move section bounds (its tests check those bounds)."""
    for index, section in enumerate(document.sections):
        if section.start <= seconds < section.end:
            return index
    return None
