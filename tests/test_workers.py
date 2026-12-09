"""Trabajo en segundo plano: solo vale el último pedido, lo que no arrancó no corre y las fallas llegan."""
from __future__ import annotations

import logging
import threading

import pytest
from PySide6.QtCore import QThreadPool

from zapada.app.ui.workers import KeyedTasks, LatestTask, background_thread_count


@pytest.fixture
def pool():
    """Un solo hilo: el orden de los trabajos queda determinado."""
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    yield pool
    pool.clear()
    pool.waitForDone()


def test_el_pool_deja_margen_en_la_maquina():
    assert background_thread_count(24) == 4
    assert background_thread_count(8) == 2
    assert background_thread_count(2) == 1
    assert background_thread_count(None) == 1


def test_al_cambiar_de_obra_rapido_solo_llega_el_ultimo_pedido(qtbot, pool):
    task = LatestTask("prueba", pool=pool)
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
    qtbot.wait(50)
    assert received == ["c"]
    assert calls == ["a", "c"]
    assert not task.is_running


def test_cancelar_descarta_el_resultado(qtbot, pool):
    task = LatestTask("prueba", pool=pool)
    received: list[object] = []
    task.finished.connect(received.append)
    task.failed.connect(received.append)
    task.start(lambda: "listo")
    task.cancel()
    pool.waitForDone()
    qtbot.wait(50)
    assert received == []
    assert not task.is_running


def test_una_falla_llega_como_mensaje_y_queda_en_el_log(qtbot, pool, caplog):
    task = LatestTask("leer algo", pool=pool)

    def broken() -> None:
        raise ValueError("archivo roto")

    with caplog.at_level(logging.ERROR), qtbot.waitSignal(task.failed, timeout=5000) as blocker:
        task.start(broken)
    assert blocker.args == ["archivo roto"]
    assert any("leer algo" in record.getMessage() for record in caplog.records)


def test_las_tareas_por_clave_no_repiten_una_en_curso(qtbot, pool):
    tasks = KeyedTasks("prueba", pool=pool)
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


def test_cancelar_todo_descarta_lo_pendiente_y_las_fallas_llevan_su_clave(qtbot, pool):
    tasks = KeyedTasks("prueba", pool=pool)
    received: list[tuple] = []
    tasks.finished.connect(lambda key, result: received.append((key, result)))
    tasks.submit(1, lambda: 1)
    tasks.cancel_all()
    pool.waitForDone()
    qtbot.wait(50)
    assert received == []

    def broken() -> None:
        raise OSError("sin permiso")

    with qtbot.waitSignal(tasks.failed, timeout=5000) as blocker:
        tasks.submit(2, broken)
    assert blocker.args == [2, "sin permiso"]


def test_un_trabajo_no_guarda_objetos_de_qt_y_borrar_la_tarea_no_rompe_su_resultado(qtbot, pool):
    """Soltar en un hilo de trabajo la última referencia a un envoltorio de Qt lo destruye fuera del hilo de la
    interfaz y corrompe el registro de Shiboken: los trabajos solo guardan objetos de Python."""
    import gc
    import weakref

    from PySide6.QtCore import QObject

    from zapada.app.ui import workers

    gate = threading.Event()
    task = LatestTask("trabajo", pool=pool)
    delivered: list = []
    task.finished.connect(delivered.append)
    task.start(gate.wait, 5)
    job_holders = [value for value in vars(workers._Job(task._owner_ref, task._generation, None, 1, "", len, ())).values()]
    assert not any(isinstance(value, QObject) for value in job_holders)

    owner_alive = weakref.ref(task)
    task.deleteLater()
    del task
    qtbot.wait(50)
    gc.collect()
    gate.set()
    pool.waitForDone()
    qtbot.wait(100)
    assert owner_alive() is None
    assert delivered == []


def test_una_llamada_desde_otro_hilo_llega_al_hilo_de_la_interfaz_y_si_el_dueno_murio_se_descarta(qtbot):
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
    qtbot.wait(50)
