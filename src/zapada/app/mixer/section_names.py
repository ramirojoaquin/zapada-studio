"""El nombre que se lee de una sección de la canción: los 6 ids del documento se traducen y un nombre propio de la
persona queda como lo escribió; si el nombre aparece más de una vez lleva su número ("Verse 2")."""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from zapada.structure.document import Section

SECTION_LABELS = {
    "intro": QT_TRANSLATE_NOOP("Sections", "Intro"),
    "verse": QT_TRANSLATE_NOOP("Sections", "Verse"),
    "chorus": QT_TRANSLATE_NOOP("Sections", "Chorus"),
    "bridge": QT_TRANSLATE_NOOP("Sections", "Bridge"),
    "solo": QT_TRANSLATE_NOOP("Sections", "Solo"),
    "outro": QT_TRANSLATE_NOOP("Sections", "Outro"),
}


def section_base_name(section: Section) -> str:
    """El nombre sin número: el id traducido o el nombre libre."""
    if section.label in SECTION_LABELS:
        return QCoreApplication.translate("Sections", SECTION_LABELS[section.label])
    return section.label


def section_text(section: Section) -> str:
    name = section_base_name(section)
    return f"{name} {section.number}" if section.number else name
