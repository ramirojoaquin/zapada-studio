"""Interface language: English in the code, every other language from its compiled i18n/zapada_<code>.qm
(zapada-studio update-translations). The languages on offer are the .qm files that exist, discovered when asked."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QObject, QTranslator, Signal

from zapada.app.ui.layout_direction import apply_layout_direction

logger = logging.getLogger(__name__)

TRANSLATIONS_DIR = Path(__file__).resolve().parent / "i18n"
DEFAULT_LANGUAGE = "en"
SYSTEM_LANGUAGE = "system"
# Qt names a bare code after its default region ("American English", "español de España"); these two read better plain.
PLAIN_NATIVE_NAMES = {"en": "English", "es": "Español"}

_installed: list[QTranslator] = []


class LanguageNotifier(QObject):
    """Avisa una sola vez por cambio de idioma, con los traductores ya instalados: cada pieza de la interfaz
    vuelve a pedir sus textos (ver live_text.py)."""

    changed = Signal()


notifier = LanguageNotifier()


def translation_file(language: str) -> Path:
    return TRANSLATIONS_DIR / f"zapada_{language}.qm"


def compiled_languages() -> list[str]:
    """Codes of the languages with a compiled translation, in the order of their native names."""
    codes = [path.stem.removeprefix("zapada_") for path in TRANSLATIONS_DIR.glob("zapada_*.qm")]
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
    """Con los textos ya en el idioma nuevo, cada ventana visible se reacomoda enseguida (compact_bar.settle_layouts).
    Los widgets se importan acá para que el idioma se pueda instalar sin interfaz (sin QApplication no hay ventanas)."""
    from PySide6.QtWidgets import QApplication

    from zapada.app.ui.compact_bar import settle_layouts

    application = QCoreApplication.instance()
    if not isinstance(application, QApplication):
        return
    for window in application.topLevelWidgets():
        if window.isVisible():
            settle_layouts(window)


def _swap_translators(language: str) -> bool:
    application = QCoreApplication.instance()
    for translator in _installed:
        application.removeTranslator(translator)
    _installed.clear()
    if language == DEFAULT_LANGUAGE or language not in compiled_languages():
        QLocale.setDefault(QLocale(QLocale.Language.English))
        return language == DEFAULT_LANGUAGE
    own = QTranslator(application)
    if not own.load(str(translation_file(language))):
        logger.error("No se pudo cargar la traducción %s", translation_file(language))
        return False
    application.installTranslator(own)
    _installed.append(own)
    qt_base = QTranslator(application)
    if qt_base.load(QLocale(language), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        application.installTranslator(qt_base)
        _installed.append(qt_base)
    QLocale.setDefault(QLocale(language))
    return True
