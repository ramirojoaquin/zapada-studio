"""Aligning corrected verses in the background: debounce, one batch per quiet period, never two jobs at once."""
from PySide6.QtTest import QTest

from zapada.app.work.lyrics_realign import QUIET_MILLISECONDS, LyricsRealignScheduler

QUIET = 60


def make_scheduler(qtbot, pending: list[int]):
    queued: list[list[int]] = []
    scheduler = LyricsRealignScheduler(lambda: list(pending), queued.append, quiet_milliseconds=QUIET)
    return scheduler, queued


def test_the_quiet_time_is_a_few_seconds():
    assert 2000 <= QUIET_MILLISECONDS <= 5000


def test_quick_corrections_go_in_one_job_with_every_pending_verse(qtbot):
    pending = [3, 5]
    scheduler, queued = make_scheduler(qtbot, pending)
    scheduler.request()
    QTest.qWait(QUIET // 2)
    scheduler.request()
    QTest.qWait(QUIET // 2)
    assert queued == []
    qtbot.waitUntil(lambda: queued == [[3, 5]], timeout=2000)
    QTest.qWait(QUIET * 2)
    assert queued == [[3, 5]]


def test_nothing_is_queued_when_no_verse_is_pending(qtbot):
    scheduler, queued = make_scheduler(qtbot, [])
    scheduler.request()
    QTest.qWait(QUIET * 3)
    assert queued == [] and not scheduler.is_busy()


def test_corrections_during_a_job_wait_for_it_and_go_in_the_next_one(qtbot):
    pending = [1]
    scheduler, queued = make_scheduler(qtbot, pending)
    scheduler.request()
    qtbot.waitUntil(lambda: queued == [[1]], timeout=2000)
    assert scheduler.is_busy()
    pending[:] = [1, 4]
    scheduler.request()
    QTest.qWait(QUIET * 3)
    assert queued == [[1]]
    pending[:] = [4]
    scheduler.job_ended()
    qtbot.waitUntil(lambda: queued == [[1], [4]], timeout=2000)


def test_a_job_that_leaves_nothing_pending_queues_nothing_more_and_cancel_stops_the_wait(qtbot):
    pending = [2]
    scheduler, queued = make_scheduler(qtbot, pending)
    scheduler.request()
    qtbot.waitUntil(lambda: queued == [[2]], timeout=2000)
    pending.clear()
    scheduler.job_ended()
    QTest.qWait(QUIET * 3)
    assert queued == [[2]] and not scheduler.is_busy()
    pending.append(7)
    scheduler.request()
    scheduler.cancel()
    QTest.qWait(QUIET * 3)
    assert queued == [[2]]
