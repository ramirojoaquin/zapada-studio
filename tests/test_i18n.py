"""install_language: a language without a compiled catalog changes nothing."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QLocale

from zapada.app import i18n
from zapada.app.i18n import install_language


def test_a_language_without_a_catalog_keeps_the_current_one(qapp, monkeypatch) -> None:
    monkeypatch.setattr(i18n, "compiled_languages", lambda: ["es", "xx"])
    try:
        assert install_language("es")
        assert not install_language("xx")
        assert QCoreApplication.translate("Help", "Close") != ""
        assert QLocale().language() == QLocale(QLocale.Language.Spanish).language()
        assert len(i18n._installed) >= 1
    finally:
        install_language("en")
