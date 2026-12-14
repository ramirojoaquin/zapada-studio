"""Every language of the list has its finished catalog and its compiled .qm, and every catalog keeps the markers of its
source texts and has every plural form its language needs. English has a catalog of its plural texts only, which
gives a count of 1 its singular."""
from __future__ import annotations

from functools import cache

import pytest
from PySide6.QtCore import QCoreApplication

from zapada.app import i18n
from zapada.app.i18n import TRANSLATIONS_DIR
from zapada.app.i18n_plurals import plural_forms
from zapada.runtime.translation_catalog import TranslationCatalog, marker_problems
from zapada.runtime.translation_languages import CATALOG_TARGETS, ENGLISH_CODE, TRANSLATION_TARGETS


@cache
def catalog(code: str) -> TranslationCatalog:
    return TranslationCatalog(TRANSLATIONS_DIR / f"zapada_{code}.ts")


@pytest.mark.parametrize("code", TRANSLATION_TARGETS)
def test_each_language_has_its_catalog_and_a_qm_only_when_finished(code):
    translations = catalog(code)
    assert translations.language == TRANSLATION_TARGETS[code]
    assert len(translations.messages) > 1000
    assert translations.path.with_suffix(".qm").is_file() == (not translations.unfinished())


@pytest.mark.parametrize("code", CATALOG_TARGETS)
def test_no_text_is_left_unfinished(code):
    unfinished = [f"{message.context}: {message.source}" for message in catalog(code).unfinished()]
    assert not unfinished, f"{len(unfinished)} unfinished: {unfinished[:10]}"


@pytest.mark.parametrize("code", CATALOG_TARGETS)
def test_each_translation_keeps_its_placeholders_accelerators_and_tags(code):
    broken = [f"{message.context}: {message.source!r} -> {form!r}: {'; '.join(problems)}"
              for message in catalog(code).messages for form in message.forms
              if form.strip() and (problems := marker_problems(message.source, form))]
    assert not broken, broken[:10]


@pytest.mark.parametrize("code", CATALOG_TARGETS)
def test_every_plural_text_has_the_forms_of_its_language(code):
    form_count = len(plural_forms(CATALOG_TARGETS[code]))
    plurals = [message for message in catalog(code).messages if message.is_plural]
    assert plurals
    assert all(len(message.forms) == form_count for message in plurals)
    assert all(all(form.strip() for form in message.forms) for message in plurals if message.is_finished)


def test_the_english_catalog_holds_every_plural_text_and_nothing_else():
    english = catalog(ENGLISH_CODE)
    spanish_plurals = {message.key for message in catalog("es").messages if message.is_plural}
    assert english.messages and all(message.is_plural for message in english.messages)
    assert {message.key for message in english.messages} == spanish_plurals
    assert english.path.with_suffix(".qm").is_file()
    assert ENGLISH_CODE not in i18n.compiled_languages()


def test_english_gives_a_count_of_one_its_singular(qapp):
    i18n.install_language(ENGLISH_CODE)
    assert QCoreApplication.translate("LibraryView", "%n works", None, 1) == "1 work"
    assert QCoreApplication.translate("LibraryView", "%n works", None, 3) == "3 works"
    assert QCoreApplication.translate("LibraryView", "%n works", None, 0) == "0 works"
