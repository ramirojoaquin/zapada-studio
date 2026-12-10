"""Helpers for the tests that drive a `WorkView` (its factory is the `work_view_factory` fixture of conftest.py)."""
from __future__ import annotations

NOTES_TIMEOUT_MS = 15000


def wait_for_notes(qtbot, view) -> None:
    """Waits until the note sources of the open work are read and the piano roll shows them."""
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=NOTES_TIMEOUT_MS)
