"""The interface translation catalogs (zapada_<code>.ts, the Qt Linguist format) read and written without Qt.

`zapada-studio update-translations` uses it to compile only the finished languages, the tests to check every catalog
and `scripts/translations.py` to hand the unfinished texts to a translator as a TSV file and write the answers back.

A text is identified by its context, its English source and its disambiguation (the `<comment>` of the .ts: the same
English word with two meanings). The translator note (`<extracomment>`) only helps the translator. Plural texts
(`numerus="yes"`) carry one translation per plural form of the language; Qt decides which form each number uses.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

UNFINISHED = "unfinished"
TSV_COLUMNS = ("context", "source", "disambiguation", "note", "plural", "translation")
# %1 and %L1 (Qt), %n (plural count), {name} (str.format) and %s or %d (printf style).
PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z_0-9]*\}|%n|%L?\d+|%[sd]")
# A single & before a letter marks the keyboard accelerator; && is a literal ampersand.
ACCELERATOR = re.compile(r"(?<!&)&(?!&)\w")
HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")
# The ordinal texts are formatted with both {ordinal} (English "2nd") and {number}, so a translation may use {number}.
ORDINAL_PLACEHOLDER, NUMBER_PLACEHOLDER = "{ordinal}", "{number}"
PLURAL_FORM = re.compile(r"\s*(\d+)\s*/\s*(\d+)")
TSV_ESCAPES = {"\\": "\\\\", "\t": "\\t", "\n": "\\n", "\r": "\\r"}
TSV_UNESCAPES = {"\\": "\\", "t": "\t", "n": "\n", "r": "\r"}

MessageKey = tuple[str, str, str]


@dataclass
class CatalogMessage:
    context: str
    source: str
    disambiguation: str
    note: str
    is_plural: bool
    forms: list[str]
    is_finished: bool
    translation: ET.Element = field(repr=False, compare=False)

    @property
    def key(self) -> MessageKey:
        return self.context, self.source, self.disambiguation


@dataclass
class ImportResult:
    written: int
    rejected: list[str]


class TranslationCatalog:
    """One zapada_<code>.ts file, parsed. Changes stay in memory until `save`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.tree = ET.parse(path)
        self.language = self.tree.getroot().get("language", "")
        self.messages = list(self._read_messages())
        self.by_key = {message.key: message for message in self.messages}

    def _read_messages(self) -> Iterable[CatalogMessage]:
        for context in self.tree.getroot().iter("context"):
            context_name = context.findtext("name") or ""
            for message in context.iter("message"):
                translation = message.find("translation")
                if translation is None:
                    translation = ET.SubElement(message, "translation", type=UNFINISHED)
                is_plural = message.get("numerus") == "yes"
                forms = ([form.text or "" for form in translation.iter("numerusform")] if is_plural
                         else [translation.text or ""])
                is_finished = translation.get("type") != UNFINISHED and all(form.strip() for form in forms)
                yield CatalogMessage(context_name, message.findtext("source") or "", message.findtext("comment") or "",
                                     message.findtext("extracomment") or "", is_plural, forms, is_finished, translation)

    def unfinished(self) -> list[CatalogMessage]:
        return [message for message in self.messages if not message.is_finished]

    def set_translation(self, message: CatalogMessage, forms: Sequence[str]) -> None:
        """Writes the translation (one text, or one per plural form) and marks it finished."""
        message.translation.attrib.pop("type", None)
        if message.is_plural:
            for element, text in zip(message.translation.iter("numerusform"), forms, strict=True):
                element.text = text
        else:
            message.translation.text = forms[0]
        message.forms = list(forms)
        message.is_finished = True

    def save(self) -> None:
        """Writes the catalog back. Its layout is not lupdate's: update-translations rewrites it in Qt's own format."""
        ET.indent(self.tree, space="    ")
        body = ET.tostring(self.tree.getroot(), encoding="unicode")
        self.path.write_text(f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n{body}\n', encoding="utf-8")


def count_unfinished(path: Path) -> int:
    return len(TranslationCatalog(path).unfinished())


def marker_problems(source: str, translation: str) -> list[str]:
    """What a translation breaks of its source: placeholders, the keyboard accelerator or the HTML tags must stay."""
    problems = []
    if ORDINAL_PLACEHOLDER in source:
        translation = translation.replace(NUMBER_PLACEHOLDER, ORDINAL_PLACEHOLDER)
    expected, found = sorted(PLACEHOLDER.findall(source)), sorted(PLACEHOLDER.findall(translation))
    if found != expected:
        problems.append(f"placeholders {found} instead of {expected}")
    expected_accelerators, found_accelerators = len(ACCELERATOR.findall(source)), len(ACCELERATOR.findall(translation))
    if found_accelerators != expected_accelerators:
        problems.append(f"{found_accelerators} keyboard accelerators (&) instead of {expected_accelerators}")
    expected_tags, found_tags = sorted(HTML_TAG.findall(source)), sorted(HTML_TAG.findall(translation))
    if found_tags != expected_tags:
        problems.append(f"HTML tags {found_tags} instead of {expected_tags}")
    return problems


def escape_field(text: str) -> str:
    return "".join(TSV_ESCAPES.get(character, character) for character in text)


def unescape_field(text: str) -> str:
    """Reverses escape_field; a backslash before any other character stays as it is."""
    return re.sub(r"\\(.)", lambda match: TSV_UNESCAPES.get(match.group(1), match.group(0)), text)


def plural_label(form: int, form_count: int, examples: Sequence[int]) -> str:
    """"2/3: n = 2, 3, 4, 22": the form, how many the language has and some numbers that use it."""
    label = f"{form + 1}/{form_count}"
    return f"{label}: n = {', '.join(map(str, examples))}" if examples else label


def export_rows(catalog: TranslationCatalog,
                plural_examples: Callable[[int], Sequence[int]] = lambda form: ()) -> list[list[str]]:
    """One row per unfinished text, or per plural form of an unfinished plural text. An outdated translation (its
    English source changed) goes in the note, for the translator to revise."""
    rows = []
    for message in catalog.unfinished():
        note = message.note
        previous = " | ".join(form for form in message.forms if form.strip())
        if previous:
            note = f"{note} (previous translation: {previous})".strip()
        for form in range(len(message.forms) if message.is_plural else 1):
            plural = plural_label(form, len(message.forms), plural_examples(form)) if message.is_plural else ""
            rows.append([message.context, message.source, message.disambiguation, note, plural, ""])
    return rows


def write_tsv(rows: Iterable[Sequence[str]], path: Path) -> None:
    lines = ["\t".join(TSV_COLUMNS), *("\t".join(escape_field(value) for value in row) for row in rows)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def import_tsv(catalog: TranslationCatalog, path: Path) -> ImportResult:
    """Writes every valid row of a TSV file (as export_rows makes it, with the translation filled in) into the catalog
    and lists the rejected ones. A plural text is written only when all its forms are present and valid."""
    rejected: list[str] = []
    plural_forms: dict[MessageKey, dict[int, str]] = {}
    plural_lines: dict[MessageKey, list[int]] = {}
    singles: dict[MessageKey, str] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != list(TSV_COLUMNS):
        return ImportResult(0, [f"line 1: the header must be the columns {' | '.join(TSV_COLUMNS)}"])
    for number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        values = [unescape_field(value) for value in line.split("\t")]
        if len(values) != len(TSV_COLUMNS):
            rejected.append(f"line {number}: {len(values)} columns instead of {len(TSV_COLUMNS)}")
            continue
        context, source, disambiguation, _note, plural, translation = values
        message = catalog.by_key.get((context, source, disambiguation))
        if message is None:
            rejected.append(f"line {number}: no such text in the catalog (context, source and disambiguation must "
                            "stay as exported)")
            continue
        problem = _row_problem(message, plural, translation)
        if problem:
            rejected.append(f"line {number}: {problem}")
            continue
        if message.is_plural:
            form = int(PLURAL_FORM.match(plural).group(1)) - 1
            if form in plural_forms.setdefault(message.key, {}):
                rejected.append(f"line {number}: plural form {form + 1} appears twice")
                continue
            plural_forms[message.key][form] = translation
            plural_lines.setdefault(message.key, []).append(number)
        elif message.key in singles:
            rejected.append(f"line {number}: the text appears twice")
        else:
            singles[message.key] = translation
    written = 0
    for key, translation in singles.items():
        catalog.set_translation(catalog.by_key[key], [translation])
        written += 1
    for key, forms in plural_forms.items():
        message = catalog.by_key[key]
        missing = [str(form + 1) for form in range(len(message.forms)) if form not in forms]
        if missing:
            rejected.extend(f"line {number}: plural form(s) {', '.join(missing)} of this text are missing or invalid"
                            for number in plural_lines[key])
            continue
        catalog.set_translation(message, [forms[form] for form in range(len(message.forms))])
        written += 1
    return ImportResult(written, rejected)


def _row_problem(message: CatalogMessage, plural: str, translation: str) -> str:
    if not translation.strip():
        return "empty translation"
    if message.is_plural:
        match = PLURAL_FORM.match(plural)
        if not match:
            return "a plural text needs its form in the plural column (as exported, for example 1/2)"
        form, form_count = int(match.group(1)), int(match.group(2))
        if form_count != len(message.forms) or not 1 <= form <= form_count:
            return f"plural form {form}/{form_count} but the language has {len(message.forms)} forms"
    elif plural.strip():
        return "the plural column must be empty for a text without plural"
    problems = marker_problems(message.source, translation)
    return "; ".join(problems)
