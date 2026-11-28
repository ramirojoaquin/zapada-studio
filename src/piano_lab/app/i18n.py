"""Idioma de la interfaz: inglés en el código, español desde i18n/piano_lab_es.qm (scripts/update-translations.sh)."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QObject, QTranslator, Signal

logger = logging.getLogger(__name__)

TRANSLATIONS_DIR = Path(__file__).resolve().parent / "i18n"
LANGUAGES = {"en": "English", "es": "Español"}
DEFAULT_LANGUAGE = "en"

_installed: list[QTranslator] = []


class LanguageNotifier(QObject):
    """Avisa una sola vez por cambio de idioma, con los traductores ya instalados: cada pieza de la interfaz
    vuelve a pedir sus textos (ver live_text.py)."""

    changed = Signal()


notifier = LanguageNotifier()


def translation_file(language: str) -> Path:
    return TRANSLATIONS_DIR / f"piano_lab_{language}.qm"


def install_language(language: str) -> bool:
    """Instala las traducciones del idioma (las de la app y las de Qt para botones estándar).

    Devuelve False si el idioma pedido no tiene archivo compilado; la interfaz queda en inglés.
    """
    is_installed = _swap_translators(language)
    notifier.changed.emit()
    return is_installed


def _swap_translators(language: str) -> bool:
    application = QCoreApplication.instance()
    for translator in _installed:
        application.removeTranslator(translator)
    _installed.clear()
    if language == DEFAULT_LANGUAGE or language not in LANGUAGES:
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
