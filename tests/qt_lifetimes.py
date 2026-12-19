"""Keeps the Qt objects a test creates alive until its teardown, and deletes them there in reverse order.

A parentless QObject or QWidget that only a local variable holds is destroyed by Python the moment the test function
returns, before the events pytest-qt still processes after the test body (timers, queued signals, deferred deletes).
Linux and Windows survive that; on the macOS runner it crashed the worker (segmentation fault in processEvents). A test
that builds such an object, or a helper it calls, registers it with `keep_alive`; the autouse fixture in `conftest.py`
(`release_kept_objects`) deletes everything registered after each test.
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject

KEPT_ALIVE: list[QObject] = []


def keep_alive[T: QObject](each: T) -> T:
    """Registers `each` to live until the test's teardown and returns it."""
    KEPT_ALIVE.append(each)
    return each


def release_kept_objects() -> None:
    """Deletes what the test registered, newest first, and carries out the deferred deletes and the pending events."""
    for each in reversed(KEPT_ALIVE):
        if shiboken6.isValid(each):
            each.deleteLater()
    KEPT_ALIVE.clear()
    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.processEvents()


def is_gone(each: QObject) -> bool:
    """Whether the C++ object was already deleted (a window with WA_DeleteOnClose after it closed)."""
    return not shiboken6.isValid(each)
