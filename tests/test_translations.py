"""Every translation file shipped in i18n/ is finished and keeps the placeholders of its source text."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from zapada.app.i18n import TRANSLATIONS_DIR
from zapada.runtime.translation_languages import TRANSLATION_TARGETS

TRANSLATION_FILES = sorted(TRANSLATIONS_DIR.glob("zapada_*.ts"))
PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z_0-9]*\}|%n|%\d+|%[sd]")
ACCELERATOR = re.compile(r"&(?!&)\w")
# The ordinal texts are formatted with both {ordinal} (English "2nd") and {number}, so a translation may use {number}.


def messages(path: Path):
    for context in ET.parse(path).getroot().iter("context"):
        for message in context.iter("message"):
            translation = message.find("translation")
            forms = [form.text or "" for form in translation.iter("numerusform")] or [translation.text or ""]
            yield context.findtext("name"), message.findtext("source"), translation, forms


def test_every_language_in_the_list_has_its_translation_file():
    assert {path.stem.removeprefix("zapada_") for path in TRANSLATION_FILES} >= set(TRANSLATION_TARGETS)
    assert all(path.with_suffix(".qm").is_file() for path in TRANSLATION_FILES)


@pytest.mark.parametrize("path", TRANSLATION_FILES, ids=lambda path: path.name)
def test_no_text_is_left_unfinished(path):
    unfinished = [f"{context}: {source}" for context, source, translation, forms in messages(path)
                  if translation.get("type") == "unfinished" or not any(form.strip() for form in forms)]
    assert not unfinished, unfinished[:10]


@pytest.mark.parametrize("path", TRANSLATION_FILES, ids=lambda path: path.name)
def test_each_translation_keeps_its_placeholders_and_accelerators(path):
    broken = []
    for context, source, _translation, forms in messages(path):
        expected = sorted(PLACEHOLDER.findall(source))
        for form in forms:
            if "{ordinal}" in source:
                form = form.replace("{number}", "{ordinal}")
            if form.strip() and sorted(PLACEHOLDER.findall(form)) != expected:
                broken.append(f"{context}: {source!r} -> {form!r}")
        if not ACCELERATOR.search(source) and any(ACCELERATOR.search(form) for form in forms):
            broken.append(f"{context}: {source!r} gains an accelerator")
    assert not broken, broken[:10]
