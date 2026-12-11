"""Every language of the list has its catalog, and a finished catalog keeps the markers of its source texts and has
every plural form its language needs. A catalog with texts left to translate has no compiled .qm (the app does not
offer it); while a language waits for its translation its "no text left unfinished" test is an expected failure."""
from __future__ import annotations

from functools import cache

import pytest

from zapada.app.i18n import TRANSLATIONS_DIR
from zapada.app.i18n_plurals import plural_forms
from zapada.runtime.translation_catalog import TranslationCatalog, marker_problems
from zapada.runtime.translation_languages import TRANSLATION_TARGETS

# Remove a language from here once its catalog is translated: the strict xfail turns its test red until then.
PENDING_TRANSLATION = frozenset({
    "pt_BR", "pt_PT", "fr", "de", "it", "nl", "pl", "ru", "uk", "tr", "cs", "sv", "da", "nb", "fi", "el", "hu", "ro",
    "ca", "ja", "zh_CN", "zh_TW", "ko", "vi", "id", "th", "hi", "ar", "he", "fa",
})
LANGUAGES = [pytest.param(code, marks=pytest.mark.xfail(reason="pending translation", strict=True))
             if code in PENDING_TRANSLATION else code for code in TRANSLATION_TARGETS]


@cache
def catalog(code: str) -> TranslationCatalog:
    return TranslationCatalog(TRANSLATIONS_DIR / f"zapada_{code}.ts")


def test_the_pending_languages_are_all_in_the_list():
    assert set(TRANSLATION_TARGETS) >= PENDING_TRANSLATION


@pytest.mark.parametrize("code", TRANSLATION_TARGETS)
def test_each_language_has_its_catalog_and_a_qm_only_when_finished(code):
    translations = catalog(code)
    assert translations.language == TRANSLATION_TARGETS[code]
    assert len(translations.messages) > 1000
    assert translations.path.with_suffix(".qm").is_file() == (not translations.unfinished())


@pytest.mark.parametrize("code", LANGUAGES)
def test_no_text_is_left_unfinished(code):
    unfinished = [f"{message.context}: {message.source}" for message in catalog(code).unfinished()]
    assert not unfinished, f"{len(unfinished)} unfinished: {unfinished[:10]}"


@pytest.mark.parametrize("code", TRANSLATION_TARGETS)
def test_each_translation_keeps_its_placeholders_accelerators_and_tags(code):
    broken = [f"{message.context}: {message.source!r} -> {form!r}: {'; '.join(problems)}"
              for message in catalog(code).messages for form in message.forms
              if form.strip() and (problems := marker_problems(message.source, form))]
    assert not broken, broken[:10]


@pytest.mark.parametrize("code", TRANSLATION_TARGETS)
def test_every_plural_text_has_the_forms_of_its_language(code):
    form_count = len(plural_forms(TRANSLATION_TARGETS[code]))
    plurals = [message for message in catalog(code).messages if message.is_plural]
    assert plurals
    assert all(len(message.forms) == form_count for message in plurals)
    assert all(all(form.strip() for form in message.forms) for message in plurals if message.is_finished)
