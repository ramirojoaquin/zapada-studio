"""Cyclic garbage with Qt objects is collected only on the main thread (app/ui/main_thread_gc.py), and a closed work
view and main window leave no cycles: they are released immediately, on the main thread.

The scenario that took the suite down with a segfault: a work view with the mixer (its process and the thread that reads
its
replies) and the live piano (in a thread, with the fake synthesizer and output) is opened and closed several times,
while another thread allocates objects with minimal collection thresholds. With Python's automatic collection that
thread released the widgets of the closed view and PySide killed the process."""
from __future__ import annotations

import gc
import threading
import weakref

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QCoreApplication, QEvent, QSettings
from test_live_piano_e2e import SilentSynth, start_in_thread
from test_mix_ui_e2e import click

from zapada.app import main_window
from zapada.app.player import mpv_video
from zapada.app.player.live_piano import LivePiano
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.app.ui import main_thread_gc
from zapada.app.work import work_loader
from zapada.app.work.work_view import WorkView

OPEN_CLOSE_ROUNDS = 3
ALLOCATIONS_PER_ROUND = 200_000
COLLECT_TIMEOUT_MS = 5000
LOAD_TIMEOUT_MS = 15000


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def eager_collection():
    """Minimal thresholds and everything earlier frozen: any thread that allocates triggers a full collection
    right away (if automatic collection is on)."""
    previous = gc.get_threshold()
    gc.collect()
    gc.freeze()
    # With the old generation empty Python does not postpone the full collection (it postpones it while what is new that
    # survived is less than a quarter of what is old).
    gc.collect()
    gc.set_threshold(10, 1, 1)
    yield
    gc.set_threshold(*previous)
    gc.unfreeze()


def allocate_in_thread(count: int) -> list[list]:
    """Like the mixer and piano reply threads or the mpv event one: Python that allocates outside the interface
    thread. The main thread waits without allocating, so an automatic collection lands on this thread. What is allocated
    stays alive, as the memory of an app that keeps running does, and counts for the thresholds."""
    allocated: list[list] = []
    thread = threading.Thread(target=lambda: allocated.extend([] for _ in range(count)), name="asignador-de-prueba")
    thread.start()
    thread.join()
    return allocated


def settings_in(tmp_path) -> AppSettings:
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def open_work_view(qtbot, tmp_path, root) -> WorkView:
    synth = SilentSynth()
    view = WorkView(JobQueue(), settings_in(tmp_path),
                    live_piano_factory=lambda clock, parent: LivePiano(clock, parent, start_in_thread(lambda: synth)))
    view.resize(1280, 800)
    view.show()
    view.live_piano.start_loading()
    view.open_work(root)
    qtbot.waitUntil(view.live_piano.is_ready, timeout=COLLECT_TIMEOUT_MS)
    qtbot.waitUntil(view.controller.is_mix_loaded, timeout=LOAD_TIMEOUT_MS)
    return view


def delete_widget(widget) -> weakref.ref:
    """Like closing a window in the app or ending a test with qtbot: Qt deletes the widget; what is left of the
    Python wrapper is told by the weak reference."""
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return weakref.ref(widget)


def open_and_close_work_view(qtbot, tmp_path, root) -> weakref.ref:
    view = open_work_view(qtbot, tmp_path, root)
    view.shutdown()
    return delete_widget(view)


class CollectionCounter:
    """Counts the garbage collections while it is active (any thread, any generation)."""

    def __init__(self) -> None:
        self.count = 0

    def __enter__(self) -> CollectionCounter:
        gc.callbacks.append(self._note)
        return self

    def __exit__(self, *_exception) -> None:
        gc.callbacks.remove(self._note)

    def _note(self, phase: str, _info: dict) -> None:
        if phase == "start":
            self.count += 1


def test_the_automatic_collection_is_off_and_the_main_thread_collects_on_a_timer(qapp):
    collector = main_thread_gc.install_main_thread_collector(qapp)
    assert not gc.isenabled()
    assert main_thread_gc.install_main_thread_collector(qapp) is collector


def test_collect_due_generation_follows_the_thresholds(eager_collection):
    gc.collect()
    assert main_thread_gc.collect_due_generation() == 0
    garbage = []
    garbage.append(garbage)
    del garbage
    kept = [[] for _ in range(20)]
    assert len(kept) == 20
    assert main_thread_gc.collect_due_generation() >= 1


def test_a_burst_between_two_rounds_reaches_the_full_collection(eager_collection):
    old_garbage = []
    old_garbage.append(old_garbage)
    gc.collect()
    del old_garbage
    burst = [[] for _ in range(10_000)]
    assert len(burst) == 10_000
    collected = []
    gc.callbacks.append(lambda phase, info: collected.append(info["generation"]) if phase == "stop" else None)
    try:
        assert main_thread_gc.collect_due_generation() >= 1
    finally:
        gc.callbacks.pop()
    assert collected == [2]


class MpvOwner:
    """Like PlayerController: creates its headless mpv (no video or audio) and reads an unavailable property."""

    def __init__(self) -> None:
        self.player = mpv_video.create_mpv(headless=True)

    def read_duration(self) -> float | None:
        return self.player.duration


def test_mpv_errors_leave_no_cycle_holding_the_caller():
    """Creating an mpv (python-mpv fails several times inside) and reading an unavailable property leaves no exception
    cycle that retains the caller's frames, with its `self`."""
    with CollectionCounter() as collections:
        owner = MpvOwner()
        mpv_player = owner.player
        assert owner.read_duration() is None
        owner_ref = weakref.ref(owner)
        del owner
        assert owner_ref() is None
    mpv_player.terminate()
    assert collections.count == 0


def test_closed_work_views_are_collected_only_in_the_main_thread(qtbot, tmp_path, monkeypatch, eager_collection):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    root = make_mix_work(tmp_path / "obra", seconds=4.0, work_id="obra-gc").root
    collecting_threads: list[str] = []

    def note_thread(phase: str, _info: dict) -> None:
        if phase == "start":
            collecting_threads.append(threading.current_thread().name)

    gc.callbacks.append(note_thread)
    try:
        for _ in range(OPEN_CLOSE_ROUNDS):
            view_ref = open_and_close_work_view(qtbot, tmp_path, root)
            allocated = allocate_in_thread(ALLOCATIONS_PER_ROUND)
            qtbot.waitUntil(lambda: view_ref() is None, timeout=COLLECT_TIMEOUT_MS)
            del allocated
    finally:
        gc.callbacks.remove(note_thread)
    assert collecting_threads
    assert set(collecting_threads) == {threading.main_thread().name}


def test_a_closed_work_view_is_freed_at_once_without_a_collection(qtbot, tmp_path, monkeypatch):
    """Without cycles (lambdas that mention their owner stored in a child, mpv observers, the keyboard scene
    over the video): the view with the mixer and the live piano is released when deleted, on the main thread."""
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    root = make_mix_work(tmp_path / "obra", seconds=4.0, work_id="obra-gc").root
    view = open_work_view(qtbot, tmp_path, root)
    with CollectionCounter() as collections:
        view.shutdown()
        view_ref = delete_widget(view)
        del view
        assert view_ref() is None
    assert collections.count == 0


def test_a_closed_main_window_with_the_mixer_is_freed_at_once_without_a_collection(qtbot, tmp_path, monkeypatch):
    """The main window with a band work with video, the Tracks panel open and the real player: when
    closed and deleted, nothing is left waiting for the collector."""
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    root = make_mix_work(tmp_path / "banda", seconds=4.0, work_id="banda-gc", with_video=True).root
    window = main_window.MainWindow(settings_in(tmp_path))
    window.resize(1600, 1000)
    window.show()
    window.open_work(root)
    # The window is deleted afterwards: F821 in the lambda.
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=LOAD_TIMEOUT_MS)  # noqa: F821
    qtbot.waitUntil(window.work_view.controller.is_mix_loaded, timeout=LOAD_TIMEOUT_MS)
    sidebar = window.work_view.sidebar
    if sidebar.current_page() != "tracks" or sidebar.is_collapsed():
        click(sidebar._buttons["tracks"])
    assert window.work_view.mix.panel.rows
    with CollectionCounter() as collections:
        window_ref = delete_widget(window)
        del window, sidebar
        assert window_ref() is None
    assert collections.count == 0
