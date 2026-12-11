"""Hands the unfinished interface texts of a language to a translator (a person or a model) and writes the answers back.

Usage:
  uv run python scripts/translations.py status
  uv run python scripts/translations.py export <language> <file.tsv>
  uv run python scripts/translations.py import <language> <file.tsv>

<language> is a code of zapada.runtime.translation_languages (pt_BR, fr, ja...), or en for the English catalog,
which holds only the plural texts. `export` writes one row per unfinished text (one per plural form for a plural
text) with the columns context, source, disambiguation, note, plural and translation; the translator fills in only
the translation column. Tabs, line breaks and backslashes inside
a field are written \\t, \\n and \\\\. `import` checks every row (same placeholders %1, %n and {name}, the same
& accelerators and HTML tags as the English source, every plural form of the language), writes the valid ones into the
.ts as finished, lists the rejected ones and runs update-translations for that language, which compiles its .qm once
nothing is left unfinished. Exit code 1 when a row was rejected.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_DIR / "src"))

from zapada.app.i18n import TRANSLATIONS_DIR
from zapada.app.i18n_plurals import plural_forms
from zapada.runtime.installers import update_translations
from zapada.runtime.translation_catalog import TranslationCatalog, count_unfinished, export_rows, import_tsv, write_tsv
from zapada.runtime.translation_languages import CATALOG_TARGETS

PLURAL_EXAMPLE_COUNT = 6


def catalog_path(language: str, directory: Path) -> Path:
    return directory / f"zapada_{language}.ts"


def show_status(directory: Path) -> int:
    for language in CATALOG_TARGETS:
        path = catalog_path(language, directory)
        state = f"{count_unfinished(path)} unfinished" if path.is_file() else "no catalog yet"
        print(f"{language}\t{state}")
    return 0


def export_language(language: str, tsv: Path, directory: Path) -> int:
    catalog = TranslationCatalog(catalog_path(language, directory))
    forms = plural_forms(CATALOG_TARGETS[language])
    rows = export_rows(catalog, lambda form: forms[form][:PLURAL_EXAMPLE_COUNT])
    write_tsv(rows, tsv)
    print(f"{language}: {len(catalog.unfinished())} unfinished texts, {len(rows)} rows written to {tsv}")
    return 0


def import_language(language: str, tsv: Path, directory: Path) -> int:
    catalog = TranslationCatalog(catalog_path(language, directory))
    result = import_tsv(catalog, tsv)
    catalog.save()
    update_translations(directory, {language: CATALOG_TARGETS[language]})
    print(f"{language}: {result.written} texts written, {len(result.rejected)} rows rejected, "
          f"{count_unfinished(catalog.path)} texts still unfinished")
    for rejection in result.rejected:
        print(rejection, file=sys.stderr)
    return 1 if result.rejected else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--directory", type=Path, default=TRANSLATIONS_DIR,
                        help="folder of the zapada_<language>.ts catalogs (default: the app's)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="unfinished texts per language")
    for name in ("export", "import"):
        command = commands.add_parser(name)
        command.add_argument("language", choices=sorted(CATALOG_TARGETS))
        command.add_argument("tsv", type=Path)
    arguments = parser.parse_args()
    if arguments.command == "status":
        return show_status(arguments.directory)
    if arguments.command == "export":
        return export_language(arguments.language, arguments.tsv, arguments.directory)
    return import_language(arguments.language, arguments.tsv, arguments.directory)


if __name__ == "__main__":
    sys.exit(main())
