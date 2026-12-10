"""Correcciones a mano de las secciones (renombrar, mover un límite): funciones puras sobre el documento."""
from __future__ import annotations

from dataclasses import replace

from zapada.structure.document import StructureDocument, number_sections

MIN_SECTION_SECONDS = 2.0


def rename_section(document: StructureDocument, index: int, label: str) -> StructureDocument:
    """Cambia el nombre de la sección `index`. Un nombre vacío o una sección que no existe dejan el documento igual."""
    name = label.strip()
    if not name or not 0 <= index < len(document.sections):
        return document
    sections = list(document.sections)
    sections[index] = replace(sections[index], label=name)
    return StructureDocument(True, number_sections(sections))


def move_boundary(document: StructureDocument, index: int, seconds: float) -> StructureDocument:
    """Mueve el límite entre la sección `index` y la siguiente a `seconds`, sin dejar a ninguna de las 2 en menos de
    MIN_SECTION_SECONDS. Un límite que no existe, o un movimiento que no cabe, deja el documento igual."""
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
