"""The step list of the import dialog scrolls exactly over its rows: folding or unfolding a stage updates the range at
once, the view never goes past the last row and there is no scroll bar when everything fits. Real clicks."""
from __future__ import annotations

import pytest
from job_queue_double import held_queue  # noqa: F401
from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from test_task_progress_compact_e2e import LAPTOP_SCREEN, SMALL_SCREEN, transcribing
from test_task_progress_layout_e2e import TALL_SCREEN, job_queue, runner  # noqa: F401
from test_task_progress_stages_e2e import finish_everything

SCREENS = [pytest.param(TALL_SCREEN, id="tall"), pytest.param(LAPTOP_SCREEN, id="1366x768"),
           pytest.param(QRect(0, 0, 1024, 600), id="small"), pytest.param(SMALL_SCREEN, id="1280x680")]


def last_group(dialog):
    """The last stage panel of the list (the widget just before the layout's closing stretch)."""
    return dialog.rows_layout.itemAt(dialog.rows_layout.count() - 2).widget()


def assert_scrolls_exactly_over_the_rows(qtbot, dialog):
    scroll = dialog.scroll
    bar = scroll.verticalScrollBar()
    # The dialog fits itself and the scroll area updates its range in event-loop turns after a fold: wait until the
    # geometry stops changing.
    snapshots = []

    def is_settled():
        QTest.qWait(10)
        snapshots.append((dialog.height(), dialog.rows_host.height(), scroll.viewport().height(), bar.maximum()))
        return len(snapshots) > 3 and len(set(snapshots[-3:])) == 1

    qtbot.waitUntil(is_settled)
    assert bar.maximum() == max(0, dialog.rows_host.height() - scroll.viewport().height())
    content = dialog.rows_host.height()
    viewport = scroll.viewport().height()
    assert bar.isVisibleTo(dialog) == (bar.maximum() > 0)
    bar.setValue(bar.maximum())
    QTest.qWait(10)
    group = last_group(dialog)
    bottom = group.mapTo(scroll.viewport(), group.rect().bottomLeft()).y() + 1
    assert bottom <= viewport
    assert bottom >= viewport - 1 or (bar.maximum() == 0 and content <= viewport)


@pytest.mark.parametrize("screen", SCREENS)
def test_the_range_follows_every_unfold_and_fold(qtbot, monkeypatch, job_queue, runner, tmp_path, screen):
    dialog, job = transcribing(qtbot, monkeypatch, job_queue, runner, tmp_path, screen=screen)
    assert_scrolls_exactly_over_the_rows(qtbot, dialog)
    for header in dialog.phase_headers:
        QTest.mouseClick(header, Qt.MouseButton.LeftButton)
        assert_scrolls_exactly_over_the_rows(qtbot, dialog)
    finish_everything(job_queue, dialog, job)
    assert_scrolls_exactly_over_the_rows(qtbot, dialog)
    for header in dialog.phase_headers:
        QTest.mouseClick(header, Qt.MouseButton.LeftButton)
        assert_scrolls_exactly_over_the_rows(qtbot, dialog)
    for header in dialog.phase_headers:
        QTest.mouseClick(header, Qt.MouseButton.LeftButton)
        assert_scrolls_exactly_over_the_rows(qtbot, dialog)
