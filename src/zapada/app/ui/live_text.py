"""Textos que se rehacen solos al cambiar el idioma: cada pieza de la interfaz registra cómo se arma su texto
(una función que llama a tr()) y se vuelve a aplicar cuando i18n.install_language avisa del cambio.

El registro vive en el módulo y se suelta cuando la pieza se destruye (señal `destroyed`).
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtWidgets import QComboBox
from shiboken6 import getCppPointer

from zapada.app.i18n import notifier

logger = logging.getLogger(__name__)

type Text = str | Callable[[], str]


def translate(context: str, text: str, disambiguation: str | None = None) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto").

    Un texto que se guarda en un atributo (el título de una página, el estado de un panel) se arma con esto y no con
    `lambda: self.tr(...)`: la lambda que menciona a su dueño cierra un ciclo de referencias, y el widget cerrado
    queda esperando al recolector de basura en vez de liberarse en el acto."""
    return QCoreApplication.translate(context, text, disambiguation)


_applies_by_owner: dict[int, list[Callable[[], None]]] = {}
_is_listening = False


def _reapply_all() -> None:
    """Rehace cada texto registrado; el fallo de uno se registra y no corta a los demás."""
    for applies in list(_applies_by_owner.values()):
        for apply in list(applies):
            try:
                apply()
            except Exception:
                logger.exception("No se pudo rehacer un texto al cambiar el idioma")


def _listen_once() -> None:
    global _is_listening
    if not _is_listening:
        _is_listening = True
        notifier.changed.connect(_reapply_all)


def _forget_when_destroyed(owner: QObject, key: int) -> None:
    """Suelta los registros de `owner` cuando Qt lo destruye. La señal `destroyed` se conecta a una función sin
    parámetros y sin mención del dueño: así PySide no arma un envoltorio del objeto a medio destruir."""

    def forget() -> None:
        _applies_by_owner.pop(key, None)

    owner.destroyed.connect(forget)


def on_language_change(owner: QObject, apply: Callable[[], None]) -> None:
    """Llama a `apply` cada vez que cambia el idioma, mientras `owner` exista (no la llama ahora).

    El registro no es un QObject hijo del dueño. Antes cada texto armaba un hijo que guardaba `apply`, una función que
    casi siempre menciona al dueño: el último decref del envoltorio del dueño caía adentro del propio borrado de Qt
    (al soltar los hijos), Shiboken seguía usando datos ya liberados del envoltorio y el proceso terminaba con
    segfault en Shiboken::BindingManager::unregisterWrapper. Ahora las funciones viven en un registro del módulo y
    se sueltan cuando `owner` emite `destroyed`, con el envoltorio del dueño ya cerrado. La clave es la dirección del
    objeto C++ (única mientras vive, y la entrada se saca antes de que se reuse), no el id() del envoltorio: si ninguna
    función menciona al dueño, su envoltorio puede liberarse y otro nuevo heredar el mismo id()."""
    _listen_once()
    key = getCppPointer(owner)[0]
    applies = _applies_by_owner.get(key)
    if applies is None:
        _applies_by_owner[key] = [apply]
        _forget_when_destroyed(owner, key)
    else:
        applies.append(apply)


def bind_call(owner: QObject, apply: Callable[[], None]) -> None:
    """Llama a `apply` ahora y cada vez que cambia el idioma."""
    apply()
    on_language_change(owner, apply)


def bind_text(widget, text: Text) -> None:
    """Texto de un botón, una etiqueta o una acción de menú. Una función lo arma en el idioma vigente y se
    rehace al cambiarlo; un str fijo (un nombre propio, un número) se asigna una vez."""
    if callable(text):
        bind_call(widget, lambda: widget.setText(text()))
    else:
        widget.setText(text)


def bind_tooltip(target, text: Text) -> None:
    """Tooltip de un widget o de una acción, con la misma regla que bind_text."""
    if callable(text):
        bind_call(target, lambda: target.setToolTip(text()))
    else:
        target.setToolTip(text)



def resolve_text(text: Text) -> str:
    """El texto en el idioma vigente: lo llama si es una función, lo devuelve si es un str."""
    return text() if callable(text) else text


def relabel_combo(owner: QObject, combo: QComboBox, label_for: Callable[[object], str]) -> None:
    """Labels the items of a combo with `label_for(data)` (the data of each item never changes) now and on every
    language change."""
    def apply() -> None:
        for index in range(combo.count()):
            combo.setItemText(index, label_for(combo.itemData(index)))

    bind_call(owner, apply)
