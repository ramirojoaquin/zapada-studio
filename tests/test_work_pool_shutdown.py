"""El pool de lectura no deja procesos vivos: se cierra con la app y, si la app muere de golpe, sus trabajadores
y el rastreador de multiprocessing también mueren."""
from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import time

import psutil
import pytest

from zapada.app.work import work_loader

ABRUPT_PARENT_CODE = (
    "import json, multiprocessing.resource_tracker as tracker, time\n"
    "from zapada.app.work import work_loader\n"
    "pool = work_loader.process_pool()\n"
    "pool.submit(work_loader.warm_up).result(timeout=60)\n"
    "workers = [process.pid for process in pool._processes.values()]\n"
    "print(json.dumps({'workers': workers, 'tracker': tracker._resource_tracker._pid}), flush=True)\n"
    "time.sleep(600)\n"
)


def is_gone(pid: int) -> bool:
    """Un proceso terminado cuenta como ido aunque su padre aún no lo haya recogido (estado zombi)."""
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_al_cerrar_el_pool_no_queda_ningun_trabajador_vivo():
    executor = work_loader.process_pool()
    executor.submit(work_loader.warm_up).result(timeout=60)
    processes = list(executor._processes.values())
    assert processes
    work_loader.shutdown_process_pool()
    for process in processes:
        process.join(timeout=10)
        assert not process.is_alive()
        with pytest.raises(ProcessLookupError):
            os.kill(process.pid, 0)


@pytest.mark.skipif(sys.platform == "win32", reason="select y SIGKILL sobre tuberías son de POSIX")
def test_si_la_app_muere_de_golpe_sus_trabajadores_y_el_rastreador_mueren():
    parent = subprocess.Popen([sys.executable, "-c", ABRUPT_PARENT_CODE], stdout=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([parent.stdout], [], [], 60)
        assert ready, "la app de prueba no arrancó el pool a tiempo"
        info = json.loads(parent.stdout.readline())
        pids = info["workers"] + [info["tracker"]]
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=10)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not all(is_gone(pid) for pid in pids):
            time.sleep(0.1)
        assert [pid for pid in pids if not is_gone(pid)] == []
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=10)
