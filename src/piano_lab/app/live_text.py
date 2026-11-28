"""Textos que se rehacen solos al cambiar el idioma: cada pieza de la interfaz registra cómo se arma su texto
(una función que llama a tr()) y se vuelve a aplicar cuando i18n.install_language avisa del cambio.

El registro vive en un QObject hijo de la pieza: si la pieza se destruye, la conexión se corta sola.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TypeAlias

from PySide6.QtCore import QObject

from piano_lab.app.i18n import notifier


Text: TypeAlias = "str | Callable[[], str]"


class _Binding(QObject):
    def __init__(self, owner: QObject, apply: Callable[[], None]) -> None:
        super().__init__(owner)
        self._apply = apply
        notifier.changed.connect(self.reapply)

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
