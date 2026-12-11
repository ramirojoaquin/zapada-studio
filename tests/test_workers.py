"""Background work: only the latest request counts, what has not started does not run and failures arrive."""
from __future__ import annotations

import logging
import threading

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThreadPool

from zapada.app.ui.workers import KeyedTasks, LatestTask, background_thread_count


@pytest.fixture
def pool():
    """A single thread: the order of the jobs is deterministic."""
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    yield pool
    pool.clear()
    pool.waitForDone()


def test_pool_leaves_headroom_on_the_machine():
    assert background_thread_count(24) == 4
    assert background_thread_count(8) == 2
    assert background_thread_count(2) == 1
    assert background_thread_count(None) == 1


def test_only_the_latest_request_is_delivered_when_changing_work_quickly(qtbot, pool):
    task = LatestTask("test", pool=pool)
    started, release = threading.Event(), threading.Event()
    calls: list[str] = []
    received: list[object] = []
    task.finished.connect(received.append)

    def blocked(name: str) -> str:
        calls.append(name)
        started.set()
        release.wait(5)
        return name

    def quick(name: str) -> str:
        calls.append(name)
        return name

    task.start(blocked, "a")
    assert started.wait(5)
    task.start(quick, "b")
    task.start(quick, "c")
    with qtbot.waitSignal(task.finished, timeout=5000):
        release.set()
    QCoreApplication.processEvents()
    assert received == ["c"]
    assert calls == ["a", "c"]
    assert not task.is_running


def test_cancel_discards_the_result(qtbot, pool):
    task = LatestTask("test", pool=pool)
    received: list[object] = []
    task.finished.connect(received.append)
    task.failed.connect(received.append)
    task.start(lambda: "ready")
    task.cancel()
    pool.waitForDone()
    QCoreApplication.processEvents()
    assert received == []
    assert not task.is_running


def test_a_failure_arrives_as_a_message_and_is_logged(qtbot, pool, caplog):
    task = LatestTask("read something", pool=pool)

    def broken() -> None:
        raise ValueError("broken file")

    with caplog.at_level(logging.ERROR), qtbot.waitSignal(task.failed, timeout=5000) as blocker:
        task.start(broken)
    assert blocker.args == ["broken file"]
    assert any("read something" in record.getMessage() for record in caplog.records)


def test_keyed_tasks_do_not_repeat_one_in_progress(qtbot, pool):
    tasks = KeyedTasks("test", pool=pool)
    release = threading.Event()
    calls: list[int] = []
    received: list[tuple] = []
    tasks.finished.connect(lambda key, result: received.append((key, result)))

    def work(key: int) -> int:
        calls.append(key)
        release.wait(5)
        return key * 10

    assert tasks.submit(1, work, 1)
    assert not tasks.submit(1, work, 1)
    assert tasks.is_pending(1)
    with qtbot.waitSignal(tasks.finished, timeout=5000):
        release.set()
    assert received == [(1, 10)]
    assert calls == [1]
    assert not tasks.is_pending(1)


def test_cancel_all_discards_pending_work_and_failures_carry_their_key(qtbot, pool):
    tasks = KeyedTasks("test", pool=pool)
    received: list[tuple] = []
    tasks.finished.connect(lambda key, result: received.append((key, result)))
    tasks.submit(1, lambda: 1)
    tasks.cancel_all()
    pool.waitForDone()
    QCoreApplication.processEvents()
    assert received == []

    def broken() -> None:
        raise OSError("no permission")

    with qtbot.waitSignal(tasks.failed, timeout=5000) as blocker:
        tasks.submit(2, broken)
    assert blocker.args == [2, "no permission"]


def test_a_job_holds_no_qt_objects_and_deleting_the_task_does_not_break_its_result(qtbot, pool):
    """Dropping the last reference to a Qt wrapper in a worker thread destroys it outside the UI thread and corrupts
    the Shiboken registry: jobs only hold plain Python objects."""
    import gc
    import weakref

    from zapada.app.ui import workers

    gate = threading.Event()
    task = LatestTask("job", pool=pool)
    delivered: list = []
    task.finished.connect(delivered.append)
    task.start(gate.wait, 5)
    job_holders = [value
                   for value in vars(workers._Job(task._owner_ref, task._generation, None, 1, "", len, ())).values()]
    assert not any(isinstance(value, QObject) for value in job_holders)

    owner_alive = weakref.ref(task)
    task.deleteLater()
    del task
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    gate.set()
    pool.waitForDone()
    QCoreApplication.processEvents()
    assert owner_alive() is None
    assert delivered == []


def test_a_call_from_another_thread_reaches_the_ui_thread_and_is_dropped_if_the_owner_died(qtbot):
    import weakref

    from zapada.app.ui.workers import post_to_main_thread

    class Receiver:
        def __init__(self) -> None:
            self.calls: list = []

        def receive(self, value: int) -> None:
            self.calls.append((value, threading.current_thread() is threading.main_thread()))

    receiver = Receiver()
    received_calls = receiver.calls
    method_ref = weakref.WeakMethod(receiver.receive)
    thread = threading.Thread(target=post_to_main_thread, args=(method_ref, 7))
    thread.start()
    thread.join()
    qtbot.waitUntil(lambda: received_calls == [(7, True)], timeout=2000)

    del receiver
    post_to_main_thread(method_ref, 8)
    QCoreApplication.processEvents()


def test_a_function_bound_to_a_qt_object_is_rejected(pool):
    """The job would hold the wrapper of a QObject in a worker thread (see workers._Relay)."""
    owner = QObject()
    task = LatestTask("test", pool=pool)
    tasks = KeyedTasks("test", pool=pool)
    with pytest.raises(TypeError):
        task.start(owner.objectName)
    with pytest.raises(TypeError):
        tasks.submit(1, owner.objectName)
    assert not task.is_running
    assert not tasks.is_pending(1)


def test_a_relay_first_requested_from_another_thread_still_delivers_to_the_ui_thread(qtbot, pool, monkeypatch):
    """The mpv event thread can be the first to post: the relay it creates must still live in the UI thread, or no
    background result reaches the interface again."""
    from zapada.app.ui import workers

    monkeypatch.setattr(workers, "_relay", None)
    created_in_thread = threading.Thread(target=workers._shared_relay)
    created_in_thread.start()
    created_in_thread.join()
    assert workers._relay.thread() is QCoreApplication.instance().thread()
    results: list = []
    task = LatestTask("test", pool=pool)
    task.finished.connect(lambda result: results.append((result,
                                                         threading.current_thread() is threading.main_thread())))
    task.start(lambda: 3)
    qtbot.waitUntil(lambda: results == [(3, True)], timeout=2000)
