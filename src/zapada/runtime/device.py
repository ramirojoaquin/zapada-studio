"""Processor of the AI engines: whatever GPU is there (NVIDIA, AMD, Intel or Apple) or CPU only.

It is the only place that decides the backend. There are 5: `cuda` (NVIDIA), `rocm` (AMD, Linux and Windows), `xpu`
(Intel Arc and Core Ultra with Arc, Windows and Linux), `mps` (Apple Silicon) and `cpu`. For torch, `cuda` and `rocm`
are the same device (`"cuda"`, because ROCm reuses that API and is told apart by `torch.version.hip`); `xpu` and `mps`
have their own.

The app passes the user's preference to the engine processes in the ZAPADA_DEVICE variable: `auto` (the best GPU torch
sees, or CPU), `cpu` (never GPU) or a specific backend (`cuda`, `rocm`, `xpu`, `mps`) to pin it by hand; a pinned
backend that torch does not see falls back to CPU. The engines read it here. It only uses the standard library and
psutil (torch arrives as an argument) so every environment can import it: the root, engines/transkun and engines/omr,
and the app, which cannot import torch: that is why GPU detection without torch (`read_gpu`) looks at the suffix of
the installed torch version (+cu126, +rocm7.14 or AMD's +rocm10.2.0 on Windows, +xpu, +cpu) and at the vendor
tools.

CPU threads, measured with 60 s of audio on a 12-core CPU (12 cores, 24 threads): 4 threads 40.9 s, 8 threads 27.2 s,
12 threads 28.2 s, 24 threads even slower (docs/app.md). Past a certain point more threads do not help, so the
physical cores are used (the process runs at a lower priority, so the interface keeps responding) with a cap,
unless the person sets a limit in Settings (`engine_options`: ZAPADA_CPU_THREADS), which then applies to torch and
ONNX in every engine.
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

from zapada.runtime import engine_options
from zapada.runtime.processes import hidden_window_options

DEVICE_ENV = "ZAPADA_DEVICE"
AUTO = "auto"
CPU = "cpu"
CUDA = "cuda"
ROCM = "rocm"
XPU = "xpu"
MPS = "mps"
GPU_BACKENDS = (CUDA, ROCM, XPU, MPS)
DEVICE_CHOICES = (AUTO, CPU, *GPU_BACKENDS)
# What is chosen in Settings: specific backends are pinned only with the environment variable.
SETTING_CHOICES = (AUTO, CPU)
# Backends torch serves with the "cuda" device (ROCm reuses it).
CUDA_API_BACKENDS = (CUDA, ROCM)
# Measured: from 8 threads on inference stops speeding up (memory, not compute, is the limit).
MAX_CPU_THREADS = 8
# Priority of a CPU AI process: it yields to the interface and the rest of the desktop.
CPU_NICENESS = 10
# Set by the job queue on the steps that run on the CPU beside the AI steps (spectrograms, chords, curation,
# sections): the step lowers its own priority when it starts, so the interface and the GPU steps go first.
LOW_PRIORITY_ENV = "ZAPADA_LOW_PRIORITY"
GPU_QUERY_TIMEOUT_SECONDS = 3
INTEL_PCI_VENDOR = "0x8086"
BYTES_PER_MB = 1 << 20
# Local suffix of the torch version (`2.14.1+cu126`) and the backend it indicates.
BUILD_TAGS = (("cu", CUDA), ("rocm", ROCM), ("xpu", XPU))


def read_preference(environ: Mapping[str, str] | None = None) -> str:
    """One of DEVICE_CHOICES; any other value (or none) counts as `auto`."""
    value = (os.environ if environ is None else environ).get(DEVICE_ENV, AUTO)
    return value if value in DEVICE_CHOICES else AUTO


def merge_preference(setting: str, environ: Mapping[str, str] | None = None) -> str:
    """The preference passed to the engines: what is chosen in Settings, unless it is `auto` and the app's environment
    pins a backend (ZAPADA_DEVICE=xpu, for example): then the environment's applies."""
    return read_preference(environ) if setting == AUTO else setting


def detect_backend(torch: Any) -> str:
    """The GPU backend this torch can use, or `cpu`. A ROCm torch answers `cuda.is_available()` and is recognized by
    `torch.version.hip`."""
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
    """The backend in use: `cpu` if requested or there is no GPU; with `auto` the one torch sees; with one pinned by
    hand, that one if torch sees it (cuda and rocm are the same API) and otherwise CPU."""
    detected = detect_backend(torch)
    if preference == CPU or detected == CPU:
        return CPU
    if preference == AUTO:
        return detected
    if preference in CUDA_API_BACKENDS and detected in CUDA_API_BACKENDS:
        return detected
    return detected if preference == detected else CPU


def torch_device_name(backend: str) -> str:
    """The torch device of a backend: `cuda` for NVIDIA and AMD, its own name for the rest."""
    return CUDA if backend in CUDA_API_BACKENDS else backend


def is_gpu_device(torch_device: str) -> bool:
    return torch_device != CPU


def progress_device(torch_device: str) -> str:
    """The processor of a torch device as the progress protocol names it (a value of `progress.DEVICES`)."""
    return "gpu" if is_gpu_device(torch_device) else "cpu"


def report_device(reporter: Any, step: str, torch_device: str, is_fallback: bool | None = None) -> None:
    """Tells the progress protocol where a step that can use the graphics card runs. On the processor it is a fallback
    (the row says it is slower) unless `is_fallback` says the processor is how that step works on this machine."""
    reporter.device(step, progress_device(torch_device), is_fallback=not is_gpu_device(torch_device)
                    if is_fallback is None else is_fallback)


def read_torch_build() -> str | None:
    """The installed torch version with its local suffix (`2.14.1+rocm7.14`), without importing it; None if it is not
    there."""
    try:
        return metadata.version("torch")
    except metadata.PackageNotFoundError:
        return None


def backend_of_build(version: str | None) -> str | None:
    """The backend a torch was built with according to its version suffix: cuda, rocm, xpu or cpu; None if the suffix
    says nothing (macOS and PyPI wheels do not carry one)."""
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
    """Whether there is an Intel GPU: on Linux by the video card's vendor (sysfs); on Windows there is no cheap query,
    so it is taken as good and the engine confirms it with torch (it falls back to CPU if it does not see it)."""
    if sys.platform == "win32":
        return True
    return any(path.read_text().strip() == INTEL_PCI_VENDOR
               for path in Path("/sys/class/drm").glob("card[0-9]*/device/vendor") if path.is_file())


def has_amd_gpu() -> bool:
    """Whether there is an AMD GPU: on Linux by the ROCm kernel driver or tools; on Windows, like Intel, it is taken as
    good (the engine install already chose ROCm by the card) and the engine confirms it with torch."""
    if sys.platform == "win32":
        return True
    return Path("/dev/kfd").exists() or shutil.which("rocm-smi") is not None or shutil.which("amd-smi") is not None


def has_nvidia_driver() -> bool:
    """Whether the machine has the NVIDIA driver: the app decides it without loading torch."""
    return shutil.which("nvidia-smi") is not None


def installed_backend(version: str | None = None) -> str | None:
    """The GPU backend the app expects from the engines, without loading torch: the installed torch's if its version
    says so (`cpu` included); without a suffix, the one the machine suggests (Apple Silicon is mps, NVIDIA is cuda);
    None if nothing suggests a GPU."""
    build = backend_of_build(read_torch_build() if version is None else version)
    if build is not None:
        return build
    if is_apple_silicon():
        return MPS
    return CUDA if has_nvidia_driver() else None


def has_gpu_driver(version: str | None = None) -> bool:
    """Whether the machine has the GPU the installed torch knows how to use (without loading torch): the app decides
    it to split the queue. With a CPU torch, or without the matching vendor's GPU, it is False."""
    backend = installed_backend(version)
    if backend == CUDA:
        return has_nvidia_driver()
    if backend == ROCM:
        return has_amd_gpu()
    if backend == XPU:
        return has_intel_gpu()
    return backend == MPS


def run_tool(command: list[str]) -> str | None:
    """Output of a vendor tool; None if it is missing, fails or takes too long."""
    try:
        return subprocess.run(command, capture_output=True, text=True, check=True,
                              timeout=GPU_QUERY_TIMEOUT_SECONDS, **hidden_window_options()).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def read_nvidia_gpu() -> dict[str, str] | None:
    output = run_tool(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"])
    try:
        name, driver = (field.strip() for field in (output or "").strip().splitlines()[0].split(",", 1))
    except (ValueError, IndexError):
        return None
    return {"backend": CUDA, "name": name, "driver": driver}


def read_windows_gpu(backend: str, vendor: str) -> dict[str, str] | None:
    """Name and driver of the first Windows video controller whose maker starts with `vendor`, via CIM; None if there
    is none or the query fails."""
    command = ["powershell", "-NoProfile", "-Command",
               "Get-CimInstance Win32_VideoController | "
               f"Where-Object {{ $_.AdapterCompatibility -like '{vendor}*' }} | "
               "Select-Object -First 1 Name, DriverVersion | ConvertTo-Json"]
    try:
        entry = json.loads(run_tool(command) or "")
        return {"backend": backend, "name": str(entry.get("Name", "")), "driver": str(entry.get("DriverVersion", ""))}
    except (ValueError, AttributeError):
        return None


def read_amd_gpu() -> dict[str, str] | None:
    """Name and driver of the AMD GPU according to rocm-smi (Linux) or the video controller (Windows); if neither
    answers but there is a GPU, the backend without a name."""
    if sys.platform == "win32":
        return read_windows_gpu(ROCM, "Advanced Micro Devices") or {"backend": ROCM, "name": "", "driver": ""}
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
    """Name and driver of the Intel GPU: xpu-smi where it exists; otherwise, on Windows, the video controller via
    CIM."""
    output = run_tool(["xpu-smi", "discovery", "-j"])
    try:
        entry = json.loads(output or "")["device_list"][0]
        return {"backend": XPU, "name": str(entry.get("device_name", "")),
                "driver": str(entry.get("driver_version", ""))}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    if sys.platform == "win32":
        return read_windows_gpu(XPU, "Intel")
    return {"backend": XPU, "name": "", "driver": ""} if has_intel_gpu() else None


def read_apple_gpu() -> dict[str, str]:
    output = run_tool(["sysctl", "-n", "machdep.cpu.brand_string"])
    return {"backend": MPS, "name": (output or "Apple Silicon").strip(), "driver": ""}


def read_gpu(version: str | None = None) -> dict[str, str] | None:
    """Backend, name and driver of the GPU the engines will use, without loading torch; None if there is none (or the
    installed torch is a CPU one). The name stays empty if the vendor tool does not report it."""
    backend = installed_backend(version)
    readers = {CUDA: read_nvidia_gpu, ROCM: read_amd_gpu, XPU: read_intel_gpu, MPS: read_apple_gpu}
    return readers[backend]() if backend in readers else None


def resolves_to_cpu(preference: str, has_gpu: bool) -> bool:
    return preference == CPU or not has_gpu


def available_cpus() -> list[int]:
    """The logical CPUs this process can use (it respects taskset and container limits where the system reports
    affinity: Linux and Windows)."""
    try:
        return sorted(psutil.Process().cpu_affinity())
    except (AttributeError, psutil.Error):
        return list(range(os.cpu_count() or 1))


def physical_core_count() -> int:
    """Physical cores this process can use: the machine's (psutil), not exceeding the available CPUs."""
    available = len(available_cpus())
    return max(1, min(psutil.cpu_count(logical=False) or available, available))


def cpu_thread_count(physical_cores: int | None = None) -> int:
    """Torch threads on CPU: all the physical cores up to MAX_CPU_THREADS (the process runs at a lower priority, so the
    interface still answers); with the limit of Settings (ZAPADA_CPU_THREADS, `engine_options`) that many instead, up
    to the logical CPUs this process can use."""
    limit = engine_options.read_thread_limit()
    if limit is not None:
        return min(limit, len(available_cpus()))
    cores = physical_core_count() if physical_cores is None else physical_cores
    return max(1, min(MAX_CPU_THREADS, cores))


def limit_threads(threads: int) -> int:
    """`threads` without passing the limit of Settings: for the engines that book a fixed number of threads."""
    limit = engine_options.read_thread_limit()
    return threads if limit is None else min(threads, limit)


def select_device(torch: Any) -> str:
    """The torch device (`cuda`, `xpu`, `mps` or `cpu`) according to the environment's preference and what torch sees.
    On CPU it pins the threads and lowers the process priority (where the system allows it)."""
    backend = resolve_backend(read_preference(), torch)
    if backend != CPU:
        if engine_options.read_thread_limit() is not None:
            torch.set_num_threads(cpu_thread_count())
        return torch_device_name(backend)
    torch.set_num_threads(cpu_thread_count())
    lower_priority()
    return CPU


def accelerator(torch: Any, torch_device: str) -> Any | None:
    """The torch module of that device (`torch.cuda`, `torch.xpu`, `torch.mps`); None on CPU."""
    return getattr(torch, torch_device, None) if is_gpu_device(torch_device) else None


def peak_memory_mb(torch: Any, torch_device: str) -> float:
    """Peak GPU memory this process reserved, in MB; 0 on CPU and where torch does not measure it (mps)."""
    measure = getattr(accelerator(torch, torch_device), "max_memory_allocated", None)
    return measure() / BYTES_PER_MB if measure is not None else 0.0


def reserved_memory_mb(torch: Any, torch_device: str) -> int:
    """GPU memory this process holds now (torch's reserved pool), in MB; 0 on CPU and where torch does not measure it
    (mps)."""
    measure = getattr(accelerator(torch, torch_device), "memory_reserved", None)
    return int(measure() // BYTES_PER_MB) if measure is not None else 0


def empty_cache(torch: Any, torch_device: str) -> None:
    """Gives torch's cached memory back to the GPU; does nothing on CPU."""
    release = getattr(accelerator(torch, torch_device), "empty_cache", None)
    if release is not None:
        release()


def read_torch_memory_mb(torch: Any, torch_device: str) -> tuple[int, int] | None:
    """(free, total) in MB of GPU 0 according to torch; None if the device does not report it (CPU, mps)."""
    query = getattr(accelerator(torch, torch_device), "mem_get_info", None)
    if query is None:
        return None
    free, total = query()
    return free // BYTES_PER_MB, total // BYTES_PER_MB


def lower_priority() -> None:
    """Lowers this process's priority: nice on POSIX and BELOW_NORMAL_PRIORITY_CLASS on Windows."""
    process = psutil.Process()
    if sys.platform == "win32":
        process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        process.nice(process.nice() + CPU_NICENESS)


def lower_priority_from_environment(environ: Mapping[str, str] | None = None) -> None:
    """Lowers this process's priority when the job queue asked for it (LOW_PRIORITY_ENV)."""
    if (os.environ if environ is None else environ).get(LOW_PRIORITY_ENV) == "1":
        lower_priority()
