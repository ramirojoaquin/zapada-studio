"""The translator tool: a TSV with the unfinished texts goes out, the translated rows come back into the catalog, and
every row that breaks a placeholder, an accelerator, an HTML tag or a plural form is rejected and listed."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from zapada.runtime.installers import update_translations
from zapada.runtime.translation_catalog import (
    TSV_COLUMNS,
    TranslationCatalog,
    escape_field,
    export_rows,
    import_tsv,
    marker_problems,
    unescape_field,
    write_tsv,
)

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
CATALOG = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="ru_RU">
<context>
    <name>Demo</name>
    <message>
        <source>Open %1</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <source>&amp;Save</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <source>&lt;b&gt;Kept:&lt;/b&gt; {kept}.</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <source>C</source>
        <comment>pan center</comment>
        <translation type="unfinished">Old</translation>
    </message>
    <message>
        <source>Done</source>
        <translation>Готово</translation>
    </message>
    <message numerus="yes">
        <source>%n pieces</source>
        <translation type="unfinished">
            <numerusform></numerusform>
            <numerusform></numerusform>
            <numerusform></numerusform>
        </translation>
    </message>
</context>
</TS>
"""


@pytest.fixture
def catalog_path(tmp_path) -> Path:
    path = tmp_path / "zapada_ru.ts"
    path.write_text(CATALOG, encoding="utf-8")
    return path


def write_rows(path: Path, rows: list[list[str]]) -> Path:
    write_tsv(rows, path)
    return path


def test_fields_survive_tabs_line_breaks_and_backslashes():
    text = "One\ttwo\nthree \\ four \\n literal"
    assert "\t" not in escape_field(text) and "\n" not in escape_field(text)
    assert unescape_field(escape_field(text)) == text


def test_the_export_has_one_row_per_unfinished_text_and_per_plural_form(catalog_path):
    rows = export_rows(TranslationCatalog(catalog_path), lambda form: [(1, 21), (2, 3), (0, 5)][form])
    assert [row[1] for row in rows] == ["Open %1", "&Save", "<b>Kept:</b> {kept}.", "C", *["%n pieces"] * 3]
    assert rows[3][2:4] == ["pan center", "(previous translation: Old)"]
    assert [row[4] for row in rows[4:]] == ["1/3: n = 1, 21", "2/3: n = 2, 3", "3/3: n = 0, 5"]
    assert all(row[5] == "" for row in rows)


def test_valid_rows_are_written_as_finished(catalog_path, tmp_path):
    rows = [["Demo", "Open %1", "", "", "", "Открыть %1"], ["Demo", "&Save", "", "", "", "&Сохранить"],
            ["Demo", "<b>Kept:</b> {kept}.", "", "", "", "<b>Сохранено:</b> {kept}."],
            ["Demo", "C", "pan center", "", "", "Ц"],
            *(["Demo", "%n pieces", "", "", f"{form}/3", text]
              for form, text in ((1, "%n часть"), (2, "%n части"), (3, "%n частей")))]
    catalog = TranslationCatalog(catalog_path)
    result = import_tsv(catalog, write_rows(tmp_path / "ru.tsv", rows))
    catalog.save()
    assert (result.written, result.rejected) == (5, [])
    saved = TranslationCatalog(catalog_path)
    assert not saved.unfinished()
    assert saved.by_key[("Demo", "%n pieces", "")].forms == ["%n часть", "%n части", "%n частей"]
    assert saved.by_key[("Demo", "C", "pan center")].forms == ["Ц"]


def test_rows_that_break_a_marker_or_do_not_match_are_rejected_and_listed(catalog_path, tmp_path):
    rows = [["Demo", "Open %1", "", "", "", "Открыть"],
            ["Demo", "&Save", "", "", "", "Сохранить"],
            ["Demo", "<b>Kept:</b> {kept}.", "", "", "", "<i>Сохранено:</i> {kept}."],
            ["Demo", "C", "", "", "", "Ц"],
            ["Demo", "Done", "", "", "1/3", "Готово"],
            ["Demo", "%n pieces", "", "", "1/3", "%n часть"],
            ["Demo", "%n pieces", "", "", "2/3", ""]]
    catalog = TranslationCatalog(catalog_path)
    tsv = write_rows(tmp_path / "ru.tsv", rows)
    tsv.write_text(tsv.read_text(encoding="utf-8") + "Demo\tonly two columns\n", encoding="utf-8")
    result = import_tsv(catalog, tsv)
    assert result.written == 0
    reasons = "\n".join(result.rejected)
    for expected in ("line 2: placeholders", "line 3: 0 keyboard accelerators", "line 4: HTML tags",
                     "line 5: no such text", "line 6: the plural column must be empty", "line 8: empty translation",
                     "line 9: 2 columns", "line 7: plural form(s) 2, 3"):
        assert expected in reasons
    assert len(catalog.unfinished()) == 5


def test_a_file_without_the_header_is_rejected_whole(catalog_path, tmp_path):
    tsv = tmp_path / "ru.tsv"
    tsv.write_text("Demo\tOpen %1\t\t\t\tОткрыть %1\n", encoding="utf-8")
    result = import_tsv(TranslationCatalog(catalog_path), tsv)
    assert result.written == 0 and result.rejected[0].startswith("line 1: the header")


def test_markers_allow_number_for_ordinal_and_treat_a_double_ampersand_as_text():
    assert marker_problems("the {ordinal}", "la {number}.ª") == []
    assert marker_problems("Rock && roll", "Rock && roll") == []
    assert marker_problems("&Open", "Abrir") == ["0 keyboard accelerators (&) instead of 1"]
    assert marker_problems('<a href="%1">site</a>', '<a href="%1">sitio</a>') == []


def test_the_script_exports_imports_and_compiles_a_finished_language(tmp_path):
    update_translations(tmp_path, {"fr": "fr_FR"})
    catalog = tmp_path / "zapada_fr.ts"
    assert catalog.is_file() and not catalog.with_suffix(".qm").exists()
    script = [sys.executable, str(REPOSITORY_DIR / "scripts" / "translations.py"), "--directory", str(tmp_path)]
    tsv = tmp_path / "fr.tsv"
    subprocess.run([*script, "export", "fr", str(tsv)], check=True, capture_output=True)
    lines = tsv.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == list(TSV_COLUMNS)
    # The English text keeps every marker, so it stands in for a translation.
    translated = ["\t".join([*fields[:5], fields[1]]) for fields in (line.split("\t") for line in lines[1:])]
    tsv.write_text("\n".join([lines[0], *translated]) + "\n", encoding="utf-8")
    imported = subprocess.run([*script, "import", "fr", str(tsv)], capture_output=True, text=True)
    assert imported.returncode == 0, imported.stderr
    assert "0 rows rejected, 0 texts still unfinished" in imported.stdout
    assert catalog.with_suffix(".qm").is_file()
    assert not TranslationCatalog(catalog).unfinished()
