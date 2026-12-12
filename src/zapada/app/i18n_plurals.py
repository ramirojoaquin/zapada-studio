"""Qt's plural rules for a language, asked to Qt itself: which numbers pick each plural form of a translation.

Qt compiles the rules of each language into the .qm, so a probe catalog with one plural text whose form i reads "i"
shows, for every number, which form Qt chooses. The translation tests check each catalog against these rules and
`scripts/translations.py` shows the translator some numbers of each form."""
from __future__ import annotations

import subprocess
import tempfile
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

from PySide6.QtCore import QTranslator

from zapada.runtime.installers import linguist_tool
from zapada.runtime.processes import hidden_window_options

PROBE_CONTEXT = "PluralProbe"
PROBE_SOURCE = "%n"
# More forms than any language has (Arabic, the most, has 6), and numbers enough to reach all of them (Arabic's last
# form starts at 100).
PROBE_FORMS = 10
PROBE_NUMBERS = range(0, 1001)


@cache
def plural_forms(target_language: str) -> tuple[tuple[int, ...], ...]:
    """For each plural form of `target_language` (as in a .ts, such as "ru_RU" or "ar"), the numbers from 0 to 1000
    that use it, in order."""
    root = ET.Element("TS", version="2.1", language=target_language)
    context = ET.SubElement(root, "context")
    ET.SubElement(context, "name").text = PROBE_CONTEXT
    message = ET.SubElement(context, "message", numerus="yes")
    ET.SubElement(message, "source").text = PROBE_SOURCE
    translation = ET.SubElement(message, "translation")
    for form in range(PROBE_FORMS):
        ET.SubElement(translation, "numerusform").text = str(form)
    with tempfile.TemporaryDirectory() as directory:
        catalog, compiled = Path(directory) / "probe.ts", Path(directory) / "probe.qm"
        ET.ElementTree(root).write(catalog, encoding="utf-8", xml_declaration=True)
        # Quiet: lrelease warns that it dropped the forms the language does not have, which is the point of the probe.
        subprocess.run([linguist_tool("pyside6-lrelease"), "-silent", str(catalog), "-qm", str(compiled)],
                       check=True, capture_output=True, **hidden_window_options())
        translator = QTranslator()
        if not translator.load(str(compiled)):
            raise RuntimeError(f"Qt could not load the plural probe for {target_language}")
        numbers_by_form: dict[int, list[int]] = {}
        for number in PROBE_NUMBERS:
            form = int(translator.translate(PROBE_CONTEXT, PROBE_SOURCE, None, number))
            numbers_by_form.setdefault(form, []).append(number)
    return tuple(tuple(numbers_by_form.get(form, ())) for form in range(max(numbers_by_form) + 1))
