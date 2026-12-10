"""Interface language: English in the code, Spanish from i18n/zapada_es.qm (zapada-studio update-translations)."""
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
    return TRANSLATIONS_DIR / f"zapada_{language}.qm"


def install_language(language: str) -> bool:
    """Instala las traducciones del idioma (las de la app y las de Qt para botones estándar).

    Devuelve False si el idioma pedido no tiene archivo compilado; la interfaz queda en inglés.
    """
    is_installed = _swap_translators(language)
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
    """The new catalog is loaded before the old translators are removed: when it fails to load nothing changes, so
    the interface and the locale (numbers, dates) stay in the same language."""
    application = QCoreApplication.instance()
    is_default = language == DEFAULT_LANGUAGE
    if not is_default and language not in LANGUAGES:
        return False
    new_translators: list[QTranslator] = []
    if not is_default:
        own = QTranslator(application)
        if not own.load(str(translation_file(language))):
            logger.error("Could not load the translation %s", translation_file(language))
            own.deleteLater()
            return False
        new_translators.append(own)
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
    QLocale.setDefault(QLocale(QLocale.Language.English if is_default else language))
    return True
