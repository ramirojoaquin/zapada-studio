"""Los textos atados al idioma: se rehacen al cambiar el idioma y el registro no deja objetos Qt hijos."""
import gc

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget
from shiboken6 import getCppPointer

from zapada.app.i18n import install_language
from zapada.app.ui import live_text
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change, translate


class TextRow(QFrame):
    """Como una fila del menú Parte: varios textos vivos que mencionan a sus widgets."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        for index in range(3):
            label = QLabel()
            button = QPushButton()
            bind_text(label, lambda index=index: f"texto {index}")
            bind_text(button, lambda index=index: f"botón {index}")
            bind_tooltip(button, lambda index=index: f"ayuda {index}")
            layout.addWidget(label)
            layout.addWidget(button)


def delete_now(widget: QObject) -> None:
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_the_registration_leaves_no_child_objects(qtbot):
    # Un QObject hijo por texto (con su función que menciona al dueño) terminaba en un segfault al borrar la pieza:
    # el último decref del envoltorio del dueño caía adentro del propio borrado de Qt.
    label = QLabel()
    qtbot.addWidget(label)
    bind_text(label, lambda: translate("Viewers", "Part"))
    assert label.findChildren(QObject) == []


def test_the_text_is_rebuilt_when_the_language_changes(qtbot):
    label = QLabel()
    qtbot.addWidget(label)
    bind_text(label, lambda: translate("Viewers", "Part"))
    try:
        install_language("es")
        assert label.text() == "Parte"
        install_language("en")
        assert label.text() == "Part"
    finally:
        install_language("en")


def test_the_functions_are_released_when_the_owner_is_deleted(qtbot):
    row = TextRow()
    owner_keys = {getCppPointer(child)[0] for child in row.findChildren(QLabel) + row.findChildren(QPushButton)}
    assert owner_keys <= set(live_text._applies_by_owner)
    delete_now(row)
    del row
    assert not owner_keys & set(live_text._applies_by_owner)


def test_a_deleted_owner_is_not_rebuilt_nor_breaks_when_the_language_changes(qtbot):
    calls = []
    owner = QLabel()
    on_language_change(owner, lambda: calls.append("rehecho"))
    delete_now(owner)
    del owner
    try:
        install_language("es")
    finally:
        install_language("en")
    assert calls == []


def test_deleting_rows_with_live_texts_leaves_no_registrations(qtbot):
    # Rehacer filas en cada actualización (menú Parte) no puede dejar registros ni envoltorios a medio liberar.
    delete_now(QLabel())
    before = len(live_text._applies_by_owner)
    for _ in range(50):
        rows = [TextRow() for _ in range(10)]
        for row in rows:
            delete_now(row)
        del rows, row
    assert len(live_text._applies_by_owner) == before


def test_the_failure_of_one_text_does_not_cut_the_others(qtbot, caplog):
    label = QLabel()
    qtbot.addWidget(label)

    def broken() -> None:
        raise ValueError("falla a propósito")

    on_language_change(label, broken)
    bind_text(label, lambda: translate("Viewers", "Part"))
    try:
        install_language("es")
        assert label.text() == "Parte"
    finally:
        install_language("en")
    assert "No se pudo rehacer un texto" in caplog.text


def test_an_owner_whose_wrapper_is_freed_is_not_confused_with_the_next(qtbot):
    # Ninguna función menciona al dueño: su envoltorio de Python se libera aunque el objeto C++ siga vivo bajo su
    # padre, y el envoltorio siguiente puede heredar el mismo id(). La clave es la dirección C++.
    parent = QWidget()
    qtbot.addWidget(parent)
    calls = []
    first = QLabel(parent)
    on_language_change(first, lambda: calls.append("primero"))
    del first
    gc.collect()
    second = QLabel(parent)
    on_language_change(second, lambda: calls.append("segundo"))
    try:
        install_language("es")
        assert sorted(calls) == ["primero", "segundo"]
        delete_now(parent.findChildren(QLabel)[0])
        calls.clear()
        install_language("en")
        assert len(calls) == 1
    finally:
        install_language("en")
