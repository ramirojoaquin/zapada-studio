"""Texts that rebuild themselves when the language changes: each piece of the interface registers how its text is
built (a function that calls tr()) and it is applied again when i18n.install_language announces the change.

The registry lives in the module and is released when the piece is destroyed (`destroyed` signal).
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtWidgets import QComboBox, QWidget
from shiboken6 import getCppPointer

from zapada.app.i18n import notifier

logger = logging.getLogger(__name__)

type Text = str | Callable[[], str]


def translate(context: str, text: str, disambiguation: str | None = None, count: int = -1) -> str:
    """Shortened QCoreApplication.translate: lupdate extracts the translate("Context", "text") calls.

    A text stored in an attribute (a page title, a panel's state) is built with this and not with `lambda:
    self.tr(...)`: a lambda that mentions its owner closes a reference cycle, and the closed widget waits for the
    garbage collector instead of being released immediately."""
    return QCoreApplication.translate(context, text, disambiguation, count)


_applies_by_owner: dict[int, list[Callable[[], None]]] = {}
_is_listening = False


def _reapply_all() -> None:
    """Rebuilds every registered text; the failure of one is logged and does not stop the others."""
    for applies in list(_applies_by_owner.values()):
        for apply in list(applies):
            try:
                apply()
            except Exception:
                logger.exception("Could not rebuild a text after the language changed")


def _listen_once() -> None:
    global _is_listening
    if not _is_listening:
        _is_listening = True
        notifier.changed.connect(_reapply_all)


def _forget_when_destroyed(owner: QObject, key: int) -> None:
    """Releases the registrations of `owner` when Qt destroys it. The `destroyed` signal is connected to a function
    with no parameters and no mention of the owner: so PySide does not build a wrapper of the half-destroyed
    object."""

    def forget() -> None:
        _applies_by_owner.pop(key, None)

    owner.destroyed.connect(forget)


def on_language_change(owner: QObject, apply: Callable[[], None]) -> None:
    """Call `apply` every time the language changes, while `owner` exists (it is not called now).

    The registry is not a child QObject of the owner: the functions live in a module registry and are released when
    `owner` emits `destroyed`, once its wrapper is closed. The key is the address of the C++ object (unique while it
    lives, and the entry is removed before it can be reused), not the id() of the wrapper: if no function mentions the
    owner, its wrapper can be freed and a new one inherit the same id()."""
    _listen_once()
    key = getCppPointer(owner)[0]
    applies = _applies_by_owner.get(key)
    if applies is None:
        _applies_by_owner[key] = [apply]
        _forget_when_destroyed(owner, key)
    else:
        applies.append(apply)


def bind_call(owner: QObject, apply: Callable[[], None]) -> None:
    """Calls `apply` now and every time the language changes."""
    apply()
    on_language_change(owner, apply)


def bind_text(widget: QWidget, text: Text) -> None:
    """Text of a button, a label or a menu action. A function builds it in the current language and it is rebuilt
    when the language changes; a fixed str (a proper name, a number) is assigned once."""
    if callable(text):
        bind_call(widget, lambda: widget.setText(text()))
    else:
        widget.setText(text)


def bind_tooltip(target, text: Text) -> None:
    """Tooltip of a widget or an action, with the same rule as bind_text."""
    if callable(text):
        bind_call(target, lambda: target.setToolTip(text()))
    else:
        target.setToolTip(text)



def resolve_text(text: Text) -> str:
    """The text in the current language: calls it if it is a function, returns it if it is a str."""
    return text() if callable(text) else text


def relabel_combo(owner: QObject, combo: QComboBox, label_for: Callable[[object], str]) -> None:
    """Labels the items of a combo with `label_for(data)` (the data of each item never changes) now and on every
    language change."""
    def apply() -> None:
        for index in range(combo.count()):
            combo.setItemText(index, label_for(combo.itemData(index)))

    bind_call(owner, apply)
