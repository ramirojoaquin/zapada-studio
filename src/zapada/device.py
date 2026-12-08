"""Procesador de los motores de IA (Transkun, Beat This): GPU NVIDIA si hay, o solo CPU.

La app pasa la preferencia del usuario a los procesos de los motores en la variable ZAPADA_DEVICE (`auto` o `cpu`);
los motores la leen acá. Solo usa la biblioteca estándar y psutil (torch llega como argumento) para que lo importen
todos los entornos: la raíz, engines/transkun y engines/omr.

Hilos en CPU, medidos con 60 s de audio en un CPU de 12 núcleos (12 núcleos, 24 hilos): 4 hilos 40,9 s, 8 hilos 27,2 s,
12 hilos 28,2 s, 24 hilos más lento todavía (docs/app.md). Pasado cierto punto más hilos no ayudan, así que se usan
los núcleos físicos menos uno (la interfaz sigue respondiendo) con un tope.
"""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from typing import Any

import psutil

DEVICE_ENV = "ZAPADA_DEVICE"
AUTO = "auto"
CPU = "cpu"
DEVICE_CHOICES = (AUTO, CPU)
# Medido: a partir de 8 hilos la inferencia deja de acelerar (la memoria, no el cálculo, es el límite).
MAX_CPU_THREADS = 8
# Prioridad de un proceso de IA en CPU: cede ante la interfaz y el resto del escritorio.
CPU_NICENESS = 10


def read_preference(environ: Mapping[str, str] | None = None) -> str:
    """`auto` o `cpu`; cualquier otro valor (o ninguno) vale `auto`."""
    value = (os.environ if environ is None else environ).get(DEVICE_ENV, AUTO)
    return value if value in DEVICE_CHOICES else AUTO


def has_nvidia_driver() -> bool:
    """Si la máquina tiene el controlador de NVIDIA: lo decide la app sin cargar torch."""
    return shutil.which("nvidia-smi") is not None


def resolves_to_cpu(preference: str, has_gpu: bool) -> bool:
    return preference == CPU or not has_gpu


def available_cpus() -> list[int]:
    """Los CPU lógicos que este proceso puede usar (respeta taskset y los límites del contenedor donde el sistema
    informa la afinidad: Linux y Windows)."""
    try:
        return sorted(psutil.Process().cpu_affinity())
    except (AttributeError, psutil.Error):
        return list(range(os.cpu_count() or 1))


def physical_core_count() -> int:
    """Núcleos físicos que puede usar este proceso: los de la máquina (psutil), sin pasar de los CPU disponibles."""
    available = len(available_cpus())
    return max(1, min(psutil.cpu_count(logical=False) or available, available))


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
    lower_priority()
    return CPU


def lower_priority() -> None:
    """Baja la prioridad de este proceso: nice en POSIX y BELOW_NORMAL_PRIORITY_CLASS en Windows."""
    process = psutil.Process()
    if sys.platform == "win32":
        process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        process.nice(process.nice() + CPU_NICENESS)
