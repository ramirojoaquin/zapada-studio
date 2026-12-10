"""Procesador de los motores de IA: la GPU que haya (NVIDIA, AMD, Intel o Apple) o solo CPU.

Es el único lugar que decide el backend. Hay 5: `cuda` (NVIDIA), `rocm` (AMD, Linux), `xpu` (Intel Arc y Core Ultra
con Arc, Windows y Linux), `mps` (Apple Silicon) y `cpu`. Para torch, `cuda` y `rocm` son el mismo dispositivo
(`"cuda"`, porque ROCm reutiliza esa API y se distingue por `torch.version.hip`); `xpu` y `mps` tienen el suyo.

La app pasa la preferencia del usuario a los procesos de los motores en la variable ZAPADA_DEVICE: `auto` (la mejor GPU
que torch vea, o CPU), `cpu` (nunca GPU) o un backend concreto (`cuda`, `rocm`, `xpu`, `mps`) para fijarlo a mano; un
backend fijado que torch no ve cae en CPU. Los motores la leen acá. Solo usa la biblioteca estándar y psutil (torch
llega como argumento) para que lo importen todos los entornos: la raíz, engines/transkun y engines/omr, y la app, que
no puede importar torch: por eso la detección de la GPU sin torch (`read_gpu`) mira el sufijo de la versión de torch
instalada (+cu126, +rocm7.14, +xpu, +cpu) y las herramientas del fabricante.

Hilos en CPU, medidos con 60 s de audio en un CPU de 12 núcleos (12 núcleos, 24 hilos): 4 hilos 40,9 s, 8 hilos 27,2 s,
12 hilos 28,2 s, 24 hilos más lento todavía (docs/app.md). Pasado cierto punto más hilos no ayudan, así que se usan
los núcleos físicos menos uno (la interfaz sigue respondiendo) con un tope.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Mapping
from importlib import metadata
from pathlib import Path
from typing import Any

import psutil

DEVICE_ENV = "ZAPADA_DEVICE"
AUTO = "auto"
CPU = "cpu"
CUDA = "cuda"
ROCM = "rocm"
XPU = "xpu"
MPS = "mps"
GPU_BACKENDS = (CUDA, ROCM, XPU, MPS)
DEVICE_CHOICES = (AUTO, CPU, *GPU_BACKENDS)
# Lo que se elige en Ajustes: los backends concretos se fijan solo con la variable de entorno.
SETTING_CHOICES = (AUTO, CPU)
# Backends que torch atiende con el dispositivo "cuda" (ROCm lo reutiliza).
CUDA_API_BACKENDS = (CUDA, ROCM)
# Medido: a partir de 8 hilos la inferencia deja de acelerar (la memoria, no el cálculo, es el límite).
MAX_CPU_THREADS = 8
# Prioridad de un proceso de IA en CPU: cede ante la interfaz y el resto del escritorio.
CPU_NICENESS = 10
GPU_QUERY_TIMEOUT_SECONDS = 3
INTEL_PCI_VENDOR = "0x8086"
BYTES_PER_MB = 1 << 20
# Sufijo local de la versión de torch (`2.14.1+cu126`) y el backend que indica.
BUILD_TAGS = (("cu", CUDA), ("rocm", ROCM), ("xpu", XPU))


def read_preference(environ: Mapping[str, str] | None = None) -> str:
    """Uno de DEVICE_CHOICES; cualquier otro valor (o ninguno) vale `auto`."""
    value = (os.environ if environ is None else environ).get(DEVICE_ENV, AUTO)
    return value if value in DEVICE_CHOICES else AUTO


def merge_preference(setting: str, environ: Mapping[str, str] | None = None) -> str:
    """La preferencia que se pasa a los motores: lo elegido en Ajustes, salvo que sea `auto` y el entorno de la app
    fije un backend (ZAPADA_DEVICE=xpu, por ejemplo): entonces vale el del entorno."""
    return read_preference(environ) if setting == AUTO else setting


def detect_backend(torch: Any) -> str:
    """El backend de GPU que este torch puede usar, o `cpu`. Un torch de ROCm responde `cuda.is_available()` y se
    reconoce por `torch.version.hip`."""
    if torch.cuda.is_available():
        return ROCM if getattr(torch.version, "hip", None) else CUDA
    xpu = getattr(torch, "xpu", None)
    if xpu is not None and xpu.is_available():
        return XPU
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    if mps is not None and mps.is_available():
        return MPS
    return CPU


def resolve_backend(preference: str, torch: Any) -> str:
    """El backend que se usa: `cpu` si se pidió o no hay GPU; con `auto` el que torch ve; con uno fijado a mano, ese
    si torch lo ve (cuda y rocm son una misma API) y si no, CPU."""
    detected = detect_backend(torch)
    if preference == CPU or detected == CPU:
        return CPU
    if preference == AUTO:
        return detected
    if preference in CUDA_API_BACKENDS and detected in CUDA_API_BACKENDS:
        return detected
    return detected if preference == detected else CPU


def torch_device_name(backend: str) -> str:
    """El dispositivo de torch de un backend: `cuda` para NVIDIA y AMD, el propio nombre para el resto."""
    return CUDA if backend in CUDA_API_BACKENDS else backend


def is_gpu_device(torch_device: str) -> bool:
    return torch_device != CPU


def progress_device(torch_device: str) -> str:
    """The processor of a torch device as the progress protocol names it (a value of `progress.DEVICES`)."""
    return "gpu" if is_gpu_device(torch_device) else "cpu"


def read_torch_build() -> str | None:
    """La versión de torch instalada con su sufijo local (`2.14.1+rocm7.14`), sin importarlo; None si no está."""
    try:
        return metadata.version("torch")
    except metadata.PackageNotFoundError:
        return None


def backend_of_build(version: str | None) -> str | None:
    """El backend con el que se compiló un torch según el sufijo de su versión: cuda, rocm, xpu o cpu; None si el
    sufijo no dice nada (las ruedas de macOS y de PyPI no lo traen)."""
    if not version or "+" not in version:
        return None
    suffix = version.split("+", 1)[1]
    if suffix == CPU:
        return CPU
    for prefix, backend in BUILD_TAGS:
        if suffix.startswith(prefix):
            return backend
    return None


def is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def has_intel_gpu() -> bool:
    """Si hay una GPU Intel: en Linux por el fabricante de la tarjeta de video (sysfs); en Windows no hay una consulta
    barata, así que se da por buena y el motor lo confirma con torch (cae en CPU si no la ve)."""
    if sys.platform == "win32":
        return True
    return any(path.read_text().strip() == INTEL_PCI_VENDOR
               for path in Path("/sys/class/drm").glob("card[0-9]*/device/vendor") if path.is_file())


def has_amd_gpu() -> bool:
    return Path("/dev/kfd").exists() or shutil.which("rocm-smi") is not None or shutil.which("amd-smi") is not None


def has_nvidia_driver() -> bool:
    """Si la máquina tiene el controlador de NVIDIA: lo decide la app sin cargar torch."""
    return shutil.which("nvidia-smi") is not None


def installed_backend(version: str | None = None) -> str | None:
    """El backend de GPU que la app espera de los motores, sin cargar torch: el del torch instalado si lo dice su
    versión (`cpu` incluido); sin sufijo, el que sugiere la máquina (Apple Silicon es mps, NVIDIA es cuda); None si
    no hay nada que sugiera una GPU."""
    build = backend_of_build(read_torch_build() if version is None else version)
    if build is not None:
        return build
    if is_apple_silicon():
        return MPS
    return CUDA if has_nvidia_driver() else None


def has_gpu_driver(version: str | None = None) -> bool:
    """Si la máquina tiene la GPU que el torch instalado sabe usar (sin cargar torch): lo decide la app para repartir
    la cola. Con un torch de CPU, o sin GPU del fabricante que corresponde, es False."""
    backend = installed_backend(version)
    if backend == CUDA:
        return has_nvidia_driver()
    if backend == ROCM:
        return has_amd_gpu()
    if backend == XPU:
        return has_intel_gpu()
    return backend == MPS


def run_tool(command: list[str]) -> str | None:
    """Salida de una herramienta del fabricante; None si no está, falla o tarda."""
    try:
        return subprocess.run(command, capture_output=True, text=True, check=True,
                              timeout=GPU_QUERY_TIMEOUT_SECONDS).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def read_nvidia_gpu() -> dict[str, str] | None:
    output = run_tool(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"])
    try:
        name, driver = (field.strip() for field in (output or "").strip().splitlines()[0].split(",", 1))
    except (ValueError, IndexError):
        return None
    return {"backend": CUDA, "name": name, "driver": driver}


def read_amd_gpu() -> dict[str, str] | None:
    """Nombre y driver de la GPU AMD según rocm-smi; si la herramienta no responde pero hay GPU, el backend sin
    nombre."""
    output = run_tool(["rocm-smi", "--showproductname", "--showdriverversion", "--json"])
    try:
        report = json.loads(output or "")
        card = next(value for key, value in report.items() if key.startswith("card"))
        name = card.get("Card Series") or card.get("Card Model") or ""
        driver = (report.get("system") or {}).get("Driver version", "")
        return {"backend": ROCM, "name": str(name), "driver": str(driver)}
    except (ValueError, StopIteration, AttributeError):
        return {"backend": ROCM, "name": "", "driver": ""} if has_amd_gpu() else None


def read_intel_gpu() -> dict[str, str] | None:
    """Nombre y driver de la GPU Intel: xpu-smi donde está; si no, en Windows el controlador de video por CIM."""
    output = run_tool(["xpu-smi", "discovery", "-j"])
    try:
        entry = json.loads(output or "")["device_list"][0]
        return {"backend": XPU, "name": str(entry.get("device_name", "")),
                "driver": str(entry.get("driver_version", ""))}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    if sys.platform == "win32":
        command = ["powershell", "-NoProfile", "-Command",
                   "Get-CimInstance Win32_VideoController | Where-Object { $_.AdapterCompatibility -like 'Intel*' } | "
                   "Select-Object -First 1 Name, DriverVersion | ConvertTo-Json"]
        try:
            entry = json.loads(run_tool(command) or "")
            return {"backend": XPU, "name": str(entry.get("Name", "")), "driver": str(entry.get("DriverVersion", ""))}
        except (ValueError, AttributeError):
            return None
    return {"backend": XPU, "name": "", "driver": ""} if has_intel_gpu() else None


def read_apple_gpu() -> dict[str, str]:
    output = run_tool(["sysctl", "-n", "machdep.cpu.brand_string"])
    return {"backend": MPS, "name": (output or "Apple Silicon").strip(), "driver": ""}


def read_gpu(version: str | None = None) -> dict[str, str] | None:
    """Backend, nombre y driver de la GPU que usarán los motores, sin cargar torch; None si no hay (o el torch
    instalado es de CPU). El nombre queda vacío si la herramienta del fabricante no lo informa."""
    backend = installed_backend(version)
    readers = {CUDA: read_nvidia_gpu, ROCM: read_amd_gpu, XPU: read_intel_gpu, MPS: read_apple_gpu}
    return readers[backend]() if backend in readers else None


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
    """El dispositivo de torch (`cuda`, `xpu`, `mps` o `cpu`) según la preferencia del entorno y lo que torch ve. En
    CPU fija los hilos y baja la prioridad del proceso (donde el sistema lo permite)."""
    backend = resolve_backend(read_preference(), torch)
    if backend != CPU:
        return torch_device_name(backend)
    torch.set_num_threads(cpu_thread_count())
    lower_priority()
    return CPU


def accelerator(torch: Any, torch_device: str) -> Any | None:
    """El módulo de torch de ese dispositivo (`torch.cuda`, `torch.xpu`, `torch.mps`); None en CPU."""
    return getattr(torch, torch_device, None) if is_gpu_device(torch_device) else None


def peak_memory_mb(torch: Any, torch_device: str) -> float:
    """Pico de memoria de la GPU que reservó este proceso, en MB; 0 en CPU y donde torch no lo mide (mps)."""
    measure = getattr(accelerator(torch, torch_device), "max_memory_allocated", None)
    return measure() / BYTES_PER_MB if measure is not None else 0.0


def empty_cache(torch: Any, torch_device: str) -> None:
    """Devuelve a la GPU la memoria en caché de torch; no hace nada en CPU."""
    release = getattr(accelerator(torch, torch_device), "empty_cache", None)
    if release is not None:
        release()


def read_torch_memory_mb(torch: Any, torch_device: str) -> tuple[int, int] | None:
    """(libre, total) en MB de la GPU 0 según torch; None si el dispositivo no lo informa (CPU, mps)."""
    query = getattr(accelerator(torch, torch_device), "mem_get_info", None)
    if query is None:
        return None
    free, total = query()
    return free // BYTES_PER_MB, total // BYTES_PER_MB


def lower_priority() -> None:
    """Baja la prioridad de este proceso: nice en POSIX y BELOW_NORMAL_PRIORITY_CLASS en Windows."""
    process = psutil.Process()
    if sys.platform == "win32":
        process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        process.nice(process.nice() + CPU_NICENESS)
