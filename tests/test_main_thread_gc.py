"""La basura cíclica con objetos Qt se recolecta solo en el hilo principal (app/main_thread_gc.py).

El escenario que tiraba la suite con segfault: una vista de obra con el mezclador (su proceso y el hilo que lee sus
respuestas) y el piano en vivo (en un hilo, con el sintetizador y la salida falsos) se abre y se cierra varias veces,
y mientras tanto otro hilo asigna objetos con umbrales de recolección mínimos. Con la recolección automática de
Python ese hilo liberaba los widgets de la vista cerrada y PySide terminaba el proceso."""
from __future__ import annotations

import gc
import threading
import weakref

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings

from mix_work import make_mix_work
from test_live_piano_e2e import SilentSynth, start_in_thread
from zapada import work
from zapada.app import main_thread_gc, work_loader
from zapada.app.jobs import JobQueue
from zapada.app.live_piano import LivePiano
from zapada.app.settings import AppSettings
from zapada.app.work_view import WorkView

OPEN_CLOSE_ROUNDS = 3
ALLOCATIONS_PER_ROUND = 200_000
COLLECT_TIMEOUT_MS = 5000


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def eager_collection():
    """Umbrales mínimos y todo lo anterior congelado: cualquier hilo que asigne dispara una recolección completa
    enseguida (si la recolección automática está prendida)."""
    previous = gc.get_threshold()
    gc.collect()
    gc.freeze()
    # Con la generación vieja vacía Python no posterga la recolección completa (la posterga mientras lo nuevo que
    # sobrevivió sea menos de un cuarto de lo viejo).
    gc.collect()
    gc.set_threshold(10, 1, 1)
    yield
    gc.set_threshold(*previous)
    gc.unfreeze()


def allocate_in_thread(count: int) -> list[list]:
    """Como los hilos de respuestas del mezclador y del piano o el de eventos de mpv: Python que asigna fuera del hilo
    de la interfaz. El hilo principal espera sin asignar, así una recolección automática cae en este hilo. Lo asignado
    queda vivo, como queda la memoria de una app que sigue andando, y cuenta para los umbrales."""
    allocated: list[list] = []
    thread = threading.Thread(target=lambda: allocated.extend([] for _ in range(count)), name="asignador-de-prueba")
    thread.start()
    thread.join()
    return allocated


def open_and_close_work_view(qtbot, tmp_path, root) -> weakref.ref:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    synth = SilentSynth()
    view = WorkView(JobQueue(), settings,
                    live_piano_factory=lambda clock, parent: LivePiano(clock, parent, start_in_thread(lambda: synth)))
    view.resize(1280, 800)
    view.show()
    view.live_piano.start_loading()
    view.open_work(root)
    qtbot.waitUntil(view.live_piano.is_ready, timeout=COLLECT_TIMEOUT_MS)
    qtbot.waitUntil(view.controller.is_mix_loaded, timeout=15000)
    view.shutdown()
    view.close()
    # Como al cerrar una ventana en la app o al terminar una prueba con qtbot: Qt borra el widget y quedan los
    # envoltorios de Python en sus ciclos, a la espera de una recolección.
    view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return weakref.ref(view)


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


def test_closed_work_views_are_collected_only_in_the_main_thread(qtbot, tmp_path, monkeypatch, eager_collection):
    monkeypatch.setattr(work, "PROXY_ROOT", tmp_path / "proxies")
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
