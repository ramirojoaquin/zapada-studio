"""Interface language: English in the code, every other language from its compiled i18n/zapada_<code>.qm
(zapada-studio update-translations, which compiles only the finished catalogs). The languages on offer are the .qm
files that exist, discovered when asked. English has a catalog too, zapada_en.qm, with only the plural texts: the
source says "%n works" and the English catalog gives "1 work" its singular."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QObject, QTranslator, Signal

from zapada.app.ui.layout_direction import apply_layout_direction

logger = logging.getLogger(__name__)

TRANSLATIONS_DIR = Path(__file__).resolve().parent / "i18n"
DEFAULT_LANGUAGE = "en"
SYSTEM_LANGUAGE = "system"
# What a new install has: follow the operating system (resolve_language falls back to DEFAULT_LANGUAGE).
DEFAULT_LANGUAGE_SETTING = SYSTEM_LANGUAGE
# Qt names a bare code after its default region ("American English", "español de España") and both Portuguese with
# names that do not say which is which ("português", "português europeu"); "Indonesia" is the country, not the language.
PLAIN_NATIVE_NAMES = {"en": "English", "es": "Español", "pt_BR": "Português (Brasil)", "pt_PT": "Português (Portugal)",
                      "id": "Bahasa Indonesia"}

_installed: list[QTranslator] = []
# The language whose translators are installed ("en" before the first install, when nothing translates yet).
installed_language = DEFAULT_LANGUAGE


class LanguageNotifier(QObject):
    """Notifies once per language change, with the translators already installed: each piece of the interface asks
    for its texts again (see live_text.py)."""

    changed = Signal()


notifier = LanguageNotifier()


def translation_file(language: str) -> Path:
    return TRANSLATIONS_DIR / f"zapada_{language}.qm"


def compiled_languages() -> list[str]:
    """Codes of the languages with a compiled translation, in the order of their native names (English, the
    source language, is not one of them although it has its plural catalog)."""
    codes = [code for path in TRANSLATIONS_DIR.glob("zapada_*.qm")
             if (code := path.stem.removeprefix("zapada_")) != DEFAULT_LANGUAGE]
    return sorted(codes, key=lambda code: language_name(code).casefold())


def language_name(code: str) -> str:
    """The language written in itself ("Español"), with its first letter in capitals."""
    name = PLAIN_NATIVE_NAMES.get(code) or QLocale(code).nativeLanguageName()
    return name[:1].upper() + name[1:] if name else code


def available_languages() -> list[tuple[str, str]]:
    """(code, native name) of English plus every compiled language, sorted by name."""
    codes = {DEFAULT_LANGUAGE, *compiled_languages()}
    return sorted(((code, language_name(code)) for code in codes), key=lambda entry: entry[1].casefold())


def language_choices() -> set[str]:
    """Every value the language setting can take."""
    return {SYSTEM_LANGUAGE, *(code for code, _name in available_languages())}


def system_ui_languages() -> list[str]:
    """The operating system's interface languages, most preferred first ("es-AR", "es", "en-US")."""
    return QLocale.system().uiLanguages()


def resolve_language(language: str) -> str:
    """Turns the setting into a language code: "system" follows the operating system (English when it has no
    translation); a code goes through as it is."""
    if language != SYSTEM_LANGUAGE:
        return language
    available = set(compiled_languages())
    for ui_language in system_ui_languages():
        code = ui_language.replace("-", "_")
        for candidate in (code, code.split("_")[0]):
            if candidate in available:
                return candidate
    return DEFAULT_LANGUAGE


def install_language(language: str) -> bool:
    """Installs the translations of a language (the app's and Qt's for the standard buttons).

    `language` is a code or "system". Returns False if the language has no compiled file: the interface stays in
    English. Right-to-left languages mirror the windows (see ui/layout_direction.py).
    """
    resolved = resolve_language(language)
    is_installed = _swap_translators(resolved)
    apply_layout_direction(resolved if is_installed else DEFAULT_LANGUAGE)
    notifier.changed.emit()
    _settle_windows()
    return is_installed


def _settle_windows() -> None:
    """With the texts already in the new language, each visible window relayouts right away
    (compact_bar.settle_layouts). The widgets are imported here so the language can be installed without an
    interface (without a QApplication there are no windows)."""
    from PySide6.QtWidgets import QApplication

    from zapada.app.ui.compact_bar import settle_layouts

    application = QCoreApplication.instance()
    if not isinstance(application, QApplication):
        return
    for window in application.topLevelWidgets():
        if window.isVisible():
            settle_layouts(window)


def _swap_translators(language: str) -> bool:
    """The new catalog is loaded before the old translators are removed: when it fails to load nothing changes, so
    the interface and the locale (numbers, dates) stay in the same language."""
    application = QCoreApplication.instance()
    is_default = language == DEFAULT_LANGUAGE
    if not is_default and language not in compiled_languages():
        return False
    new_translators: list[QTranslator] = []
    own = QTranslator(application)
    if own.load(str(translation_file(language))):
        new_translators.append(own)
    else:
        own.deleteLater()
        if not is_default:
            logger.error("Could not load the translation %s", translation_file(language))
            return False
        # Without its plural catalog English still works: a count of 1 reads "1 works".
        logger.warning("Could not load the English plural forms %s", translation_file(language))
    if not is_default:
        qt_base = QTranslator(application)
        if qt_base.load(QLocale(language), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            new_translators.append(qt_base)
        else:
            qt_base.deleteLater()
    for translator in _installed:
        application.removeTranslator(translator)
        translator.deleteLater()
    _installed.clear()
    for translator in new_translators:
        application.installTranslator(translator)
        _installed.append(translator)
    global installed_language
    installed_language = language
    QLocale.setDefault(QLocale(QLocale.Language.English if is_default else language))
    return True
