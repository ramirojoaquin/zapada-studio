"""Los textos atados al idioma: se rehacen al cambiarlo y su registro no arma un metaobjeto por instancia."""
from PySide6.QtWidgets import QLabel

from zapada.app.i18n import install_language
from zapada.app.ui.live_text import _Binding, bind_text, translate


def test_el_registro_usa_un_slot_declarado_y_no_un_metaobjeto_dinamico(qtbot):
    # Un slot sin @Slot le arma a cada instancia su metaobjeto dinámico (__METAOBJECT__): con miles de filas del menú
    # Parte rehechas por deleteLater, ese camino dejaba un envoltorio liberado registrado en Shiboken (segfault).
    label = QLabel()
    qtbot.addWidget(label)
    bind_text(label, lambda: translate("Viewers", "Part"))
    bindings = label.findChildren(_Binding)
    assert len(bindings) == 1
    assert "__METAOBJECT__" not in bindings[0].__dict__
    assert bindings[0].metaObject().indexOfSlot("reapply()") >= 0


def test_el_texto_se_rehace_al_cambiar_el_idioma(qtbot):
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
