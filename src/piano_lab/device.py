"""Procesador de los motores de IA (Transkun, Beat This): GPU NVIDIA si hay, o solo CPU.

La app pasa la preferencia del usuario a los procesos de los motores en la variable PIANO_LAB_DEVICE (`auto` o `cpu`);
los motores la leen acá. Solo usa la biblioteca estándar (torch llega como argumento) para que lo importen todos los
entornos: la raíz, engines/transkun y engines/omr.

Hilos en CPU, medidos con 60 s de audio en un CPU de 12 núcleos (12 núcleos, 24 hilos): 4 hilos 40,9 s, 8 hilos 27,2 s,
12 hilos 28,2 s, 24 hilos más lento todavía (docs/app.md). Pasado cierto punto más hilos no ayudan, así que se usan
los núcleos físicos menos uno (la interfaz sigue respondiendo) con un tope.
"""
from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

DEVICE_ENV = "PIANO_LAB_DEVICE"
AUTO = "auto"
CPU = "cpu"
DEVICE_CHOICES = (AUTO, CPU)
# Medido: a partir de 8 hilos la inferencia deja de acelerar (la memoria, no el cálculo, es el límite).
MAX_CPU_THREADS = 8
# Prioridad de un proceso de IA en CPU: cede ante la interfaz y el resto del escritorio.
CPU_NICENESS = 10
SYSFS_CPU = Path("/sys/devices/system/cpu")


def read_preference(environ: Mapping[str, str] | None = None) -> str:
    """`auto` o `cpu`; cualquier otro valor (o ninguno) vale `auto`."""
    value = (os.environ if environ is None else environ).get(DEVICE_ENV, AUTO)
    return value if value in DEVICE_CHOICES else AUTO


def has_nvidia_driver() -> bool:
    """Si la máquina tiene el controlador de NVIDIA: lo decide la app sin cargar torch."""
    return Path("/proc/driver/nvidia/version").exists() or shutil.which("nvidia-smi") is not None


def resolves_to_cpu(preference: str, has_gpu: bool) -> bool:
    return preference == CPU or not has_gpu


def available_cpus() -> list[int]:
    """Los CPU lógicos que este proceso puede usar (respeta taskset y los límites del contenedor)."""
    if hasattr(os, "sched_getaffinity"):
        return sorted(os.sched_getaffinity(0))
    return list(range(os.cpu_count() or 1))


def _core_key(cpu: int) -> tuple[str, str] | None:
    """Identifica el núcleo físico de un CPU lógico (dos hilos del mismo núcleo comparten la clave); None si el
    sistema no lo informa."""
    topology = SYSFS_CPU / f"cpu{cpu}" / "topology"
    try:
        return ((topology / "physical_package_id").read_text().strip(), (topology / "core_id").read_text().strip())
    except OSError:
        return None


def physical_core_count() -> int:
    cpus = available_cpus()
    keys = [_core_key(cpu) for cpu in cpus]
    if any(key is None for key in keys):
        return len(cpus)
    return len(set(keys))


def cpu_thread_count(physical_cores: int | None = None) -> int:
    """Hilos de torch en CPU: los núcleos físicos menos uno, entre 1 y MAX_CPU_THREADS."""
    cores = physical_core_count() if physical_cores is None else physical_cores
    return max(1, min(MAX_CPU_THREADS, cores - 1))


def select_device(torch: Any) -> str:
    """`cuda` o `cpu` según la preferencia del entorno y lo que torch ve. En CPU fija los hilos y baja la prioridad
    del proceso (donde el sistema lo permite)."""
    is_cpu = resolves_to_cpu(read_preference(), torch.cuda.is_available())
    if not is_cpu:
        return "cuda"
    torch.set_num_threads(cpu_thread_count())
    if hasattr(os, "nice"):
        os.nice(CPU_NICENESS)
    return CPU
