"""La marca en la ventana real: ícono de la aplicación, logo en el encabezado de la biblioteca (y título de la obra al
abrir una), y el logo del Acerca de abierto con un clic real."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
from test_staff_pane import make_work, open_work, process_pool, reliable_score, window  # noqa: F401

from zapada.app import main_window
from zapada.app.dialogs.about_dialog import AboutDialog
from zapada.app.i18n import install_language

LEFT = Qt.MouseButton.LeftButton


def visible_texts(widget) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel) if label.isVisibleTo(widget)]


def test_la_aplicacion_tiene_el_icono_de_la_marca(qtbot):
    main_window.identify_application(QApplication.instance())
    assert not QApplication.windowIcon().isNull()


def test_el_encabezado_muestra_el_logo_en_la_biblioteca_y_el_titulo_en_una_obra(qtbot, tmp_path, window):
    install_language("en")
    header = window.header
    assert header.logo_label.isVisible()
    assert header.logo_label.accessibleName() == "Zapada Studio"
    assert header.logo_label.height() < header.height()
    assert "Zapada Studio" not in visible_texts(header)

    open_work(qtbot, window, make_work(tmp_path / "Mi obra"))
    assert not header.logo_label.isVisible()
    assert header.title_label.isVisible()
    assert header.title_label.text() == "Mi obra"

    QTest.mouseClick(header.back_button, LEFT)
    assert header.logo_label.isVisible()
    assert not header.title_label.isVisible()
    assert "Zapada Studio" not in visible_texts(header)


def test_el_acerca_de_muestra_el_logo_tras_un_clic_en_el_boton_de_informacion(qtbot, window):
    install_language("en")
    seen: list[tuple[bool, str, bool]] = []

    def look_and_close() -> None:
        dialog = next(widget for widget in QApplication.topLevelWidgets()
                      if isinstance(widget, AboutDialog) and widget.isVisible())
        label = dialog.wordmark_label
        seen.append((label.isVisible(), label.accessibleName(), label.pixmap().isNull()))
        dialog.accept()

    QTimer.singleShot(100, look_and_close)
    QTest.mouseClick(window.header.about_button, LEFT)
    assert seen == [(True, "Zapada Studio", False)]
