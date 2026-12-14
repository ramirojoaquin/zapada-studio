"""The name read for a song section: the 6 ids of the document are translated and a person's own name stays as written;
if the name appears more than once it carries its number ("Verse 2")."""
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
    """The name without a number: the translated id or the free name."""
    if section.label in SECTION_LABELS:
        return QCoreApplication.translate("Sections", SECTION_LABELS[section.label])
    return section.label


def section_text(section: Section) -> str:
    name = section_base_name(section)
    return f"{name} {section.number}" if section.number else name
