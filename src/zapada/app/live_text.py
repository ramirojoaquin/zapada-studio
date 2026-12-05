"""Textos que se rehacen solos al cambiar el idioma: cada pieza de la interfaz registra cómo se arma su texto
(una función que llama a tr()) y se vuelve a aplicar cuando i18n.install_language avisa del cambio.

El registro vive en un QObject hijo de la pieza: si la pieza se destruye, la conexión se corta sola.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TypeAlias

from PySide6.QtCore import QCoreApplication, QObject, Slot

from zapada.app.i18n import notifier


Text: TypeAlias = "str | Callable[[], str]"


def translate(context: str, text: str, disambiguation: str | None = None) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto").

    Un texto que se guarda en un atributo (el título de una página, el estado de un panel) se arma con esto y no con
    `lambda: self.tr(...)`: la lambda que menciona a su dueño cierra un ciclo de referencias, y el widget cerrado
    queda esperando al recolector de basura en vez de liberarse en el acto."""
    return QCoreApplication.translate(context, text, disambiguation)


class _Binding(QObject):
    """El slot va declarado con @Slot: conectar un método sin declarar hace que PySide le arme a cada instancia su
    propio metaobjeto dinámico (`__METAOBJECT__` en el __dict__ del envoltorio). Con miles de estos objetos creados y
    destruidos por deleteLater (las filas del menú Parte se rehacen en cada actualización), ese camino terminaba en
    un envoltorio liberado que Shiboken seguía teniendo registrado, y el destructor de Qt lo tocaba: segfault."""

    def __init__(self, owner: QObject, apply: Callable[[], None]) -> None:
        super().__init__(owner)
        self._apply = apply
        notifier.changed.connect(self.reapply)

    @Slot()
    def reapply(self) -> None:
        self._apply()


def on_language_change(owner: QObject, apply: Callable[[], None]) -> None:
    """Llama a `apply` cada vez que cambia el idioma, mientras `owner` exista (no la llama ahora)."""
    _Binding(owner, apply)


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
