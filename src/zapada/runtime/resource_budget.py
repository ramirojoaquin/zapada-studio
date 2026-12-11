"""Presupuesto de recursos de la cola de trabajos: cuántos pasos caben a la vez en esta máquina.

Cada paso del pipeline pide una VRAM, una RAM y unos núcleos (de las mediciones de docs/app.md, "Recursos por paso",
con margen). La cola arranca un paso solo si lo que pide entra en lo que la máquina tiene libre en ese momento:
VRAM libre según torch si el proceso ya lo tiene o según nvidia-smi y rocm-smi (la app no carga torch), RAM disponible
según psutil y núcleos físicos. Lo que ya usan otros procesos (el escritorio, otros programas) no está disponible: se
lee de la máquina, no se supone. Sin Qt ni torch, para que lo importen la app y las pruebas.

Un paso recién arrancado todavía no cargó su modelo, así que la lectura de memoria libre no lo refleja: durante
RAMP_SECONDS se le reserva lo que pide. Pasado ese tiempo ya está en la lectura.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from zapada.runtime import device, locations
from zapada.runtime.observed_costs import ObservedPeak, read_observed_peaks

logger = logging.getLogger(__name__)

# File lock that tests, measurements and benches take around a GPU run (a flock, so the `flock` command shares it).
GPU_LOCK_VARIABLE = "ZAPADA_GPU_LOCK"
GPU_LOCK_NAME = "gpu.lock"

AUTOMATIC = "automatic"
MANUAL = "manual"
PARALLEL_MODES = (AUTOMATIC, MANUAL)
# Cupos de la regla manual por omisión (los de siempre) y sus topes en Settings.
DEFAULT_MANUAL_GPU_JOBS = 1
DEFAULT_MANUAL_CPU_JOBS = 3
MAX_MANUAL_GPU_JOBS = 8
MAX_MANUAL_CPU_JOBS = 12
# Colchones que se dejan libres en el modo automático.
VRAM_MARGIN_MB = 256
RAM_MARGIN_MB = 2048
# Un paso de CPU (ffmpeg, espectrograma, partitura) ocupa unos núcleos físicos; un paso de IA en la GPU casi no usa CPU.
CORES_PER_CPU_JOB = 4
# Manual mode: CPU jobs that run beside an AI transcription on the CPU, which already takes the cores.
MAX_CPU_JOBS_BESIDE_CPU_TRANSCRIPTION = 1
# Cuánto tarda un paso recién arrancado en reflejarse en la memoria libre (carga de modelo y primeras pasadas).
RAMP_SECONDS = 45.0
# Variable con la que el modo manual fija las cabezas por pasada del Mega a las 8 de siempre (el automático las
# calcula).
MEGA_PASS_SIZE_ENV = "ZAPADA_MEGA_PASS_SIZE"
MANUAL_MEGA_PASS_SIZE = 8
# Cabezas por pasada del Mega (separate-others): cada pasada repite el tronco, así que más cabezas son menos pasadas
# (medido en docs/app.md: de 8 a 27 cabezas, 2,0 veces más rápido). Cada ranura de más cuesta unos 170 MB de VRAM.
MEGA_STAGE = "separate-others"
MEGA_BASE_PASS_SIZE = 8
MEGA_MAX_PASS_SIZE = 27
MEGA_SLOT_VRAM_MB = 170
# Partes de CPU de transcribe-tracks a la vez: el modo manual fija las 3 de siempre (tracks_transcription.
# CPU_PARALLEL_PARTS); el automático las calcula con pick_track_parts y las pasa en esta variable.
TRACK_PARTS_ENV = "ZAPADA_TRACK_PARTS"
MANUAL_TRACK_PARTS = 3
MAX_TRACK_PARTS = 6
# RAM que suma cada parte de CPU en marcha (SwiftF0, Basic Pitch, golpes) sobre la base del paso.
TRACK_PART_RAM_MB = 600
BYTES_PER_MB = 1 << 20
# ru_maxrss: kilobytes en Linux, bytes en macOS.
MAX_RSS_BYTES_PER_UNIT = {"darwin": 1}
MAX_RSS_DEFAULT_BYTES_PER_UNIT = 1024
GPU_QUERY_TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class StepCost:
    """Lo que pide un paso: VRAM (0 en CPU), RAM pico y núcleos físicos que ocupa."""

    vram_mb: int = 0
    ram_mb: int = 0
    cores: int = 0


# Pasos de IA en la GPU: pico por proceso medido sobre canciones enteras de 3, 5 y 8 min (docs/app.md, "Recursos por
# paso") más margen. La VRAM no depende de la duración (los bloques entran de a uno); la RAM sí, y aquí va la de 8 min.
# lyrics y las transcripciones siguen con el recorte de 60 s hasta medirlos enteros (la cola aprende el real).
GPU_STEP_COSTS: dict[str, StepCost] = {
    # En el peor caso (el tramo dudoso se separa con BS-Roformer-SW); con CLAP claro no pasa de unos MB.
    "detect-mode": StepCost(vram_mb=3100, ram_mb=2400),
    "separate-stems": StepCost(vram_mb=2600, ram_mb=4400),
    "separate-vocals": StepCost(vram_mb=3300, ram_mb=2600),
    "separate-drums": StepCost(vram_mb=1300, ram_mb=3000),
    "transcribe-tracks": StepCost(vram_mb=1800, ram_mb=3000),
    "separate-others": StepCost(vram_mb=2200, ram_mb=4600),
    "lyrics": StepCost(vram_mb=3800, ram_mb=4500),
    "transcribe-audio": StepCost(vram_mb=1600, ram_mb=2200),
    "transcribe-piano-stem": StepCost(vram_mb=1600, ram_mb=2200),
    "transcribe-track": StepCost(vram_mb=1800, ram_mb=3000),
}
# VRAM que se pide a un paso de IA que no figura arriba.
NEEDED_VRAM_FALLBACK_MB = 4200
# El resto de los pasos (CPU): RAM típica y núcleos.
CPU_STEP_COST = StepCost(ram_mb=1500, cores=CORES_PER_CPU_JOB)
# Un paso de IA que corre en CPU: sus hilos (device.cpu_thread_count) y la RAM medida en CPU (docs/app.md).
# RAM pico medida de cada paso de IA con ZAPADA_DEVICE=cpu (excerpt de 60 s)
CPU_AI_STEP_RAM_MB: dict[str, int] = {
    "detect-mode": 1400, "separate-stems": 2700, "separate-vocals": 3300, "separate-drums": 3300,
    "transcribe-tracks": 3000, "separate-others": 3200,
    "lyrics": 5800, "transcribe-audio": 1800, "transcribe-piano-stem": 1800, "transcribe-track": 3000,
}
DEFAULT_CPU_AI_RAM_MB = 4000


@dataclass(frozen=True)
class Machine:
    """Lo libre ahora: VRAM (None si no hay GPU que responda), RAM disponible y núcleos físicos."""

    free_vram_mb: int | None
    free_ram_mb: int
    physical_cores: int


@dataclass(frozen=True)
class ParallelSetting:
    """Ajuste de Settings: automático según la máquina, o cupos fijos de GPU y de CPU."""

    mode: str = AUTOMATIC
    gpu_jobs: int = DEFAULT_MANUAL_GPU_JOBS
    cpu_jobs: int = DEFAULT_MANUAL_CPU_JOBS

    @property
    def is_automatic(self) -> bool:
        return self.mode == AUTOMATIC


MANUAL_DEFAULT = ParallelSetting(MANUAL)


@dataclass(frozen=True)
class RunningStep:
    """Un paso que ya corre: lo que pide y hace cuántos segundos arrancó."""

    cost: StepCost
    is_gpu_resource: bool
    age_seconds: float


def read_nvidia_vram_mb() -> tuple[int, int] | None:
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=GPU_QUERY_TIMEOUT_SECONDS)
        free, total = (int(value) for value in result.stdout.strip().splitlines()[0].split(","))
        return free, total
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def read_amd_vram_mb() -> tuple[int, int] | None:
    """(libre, total) de la GPU AMD 0 según rocm-smi, que informa bytes totales y usados."""
    try:
        result = subprocess.run(["rocm-smi", "--showmeminfo", "vram", "--json"],
                                capture_output=True, text=True, check=True, timeout=GPU_QUERY_TIMEOUT_SECONDS)
        report = json.loads(result.stdout)
        card = next(value for key, value in sorted(report.items()) if key.startswith("card"))
        total, used = int(card["VRAM Total Memory (B)"]), int(card["VRAM Total Used Memory (B)"])
        return (total - used) // BYTES_PER_MB, total // BYTES_PER_MB
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration, AttributeError):
        return None


def read_torch_vram_mb(torch: Any) -> tuple[int, int] | None:
    backend = device.detect_backend(torch)
    return None if backend == device.CPU else device.read_torch_memory_mb(torch, device.torch_device_name(backend))


def read_vram_mb(can_import_torch: bool = False) -> tuple[int, int] | None:
    """(libre, total) en MB de la GPU 0; None si no hay GPU o no se puede medir. Es la única consulta de VRAM: la usan
    la cola y los motores. Un proceso que ya cargó torch (los motores) le pregunta a torch, que sirve para NVIDIA, AMD e
    Intel; la app, que no puede importarlo, usa la herramienta del fabricante (nvidia-smi, rocm-smi). Donde no hay
    herramienta (Intel) la app no tiene lectura y la cola corre un paso de IA a la vez; un motor que no tiene torch
    cargado todavía lo importa con `can_import_torch`."""
    torch = sys.modules.get("torch")
    if torch is not None:
        return read_torch_vram_mb(torch)
    backend = device.installed_backend()
    reading = {device.CUDA: read_nvidia_vram_mb, device.ROCM: read_amd_vram_mb}.get(backend, lambda: None)()
    if reading is None and can_import_torch and backend in device.GPU_BACKENDS:
        import torch as imported_torch
        return read_torch_vram_mb(imported_torch)
    return reading


def read_free_vram_mb(can_import_torch: bool = False) -> int | None:
    """Memoria libre de la GPU 0 en MB; None si no hay GPU que responda (ver `read_vram_mb`)."""
    reading = read_vram_mb(can_import_torch)
    return None if reading is None else reading[0]


def read_available_ram_mb() -> int:
    """RAM que se puede pedir sin empujar al sistema a la swap, en MB (MemAvailable en Linux; el equivalente de psutil
    en Windows y macOS)."""
    return psutil.virtual_memory().available // BYTES_PER_MB


def read_gpu_memory_by_pid() -> dict[int, int]:
    """VRAM en MB que usa cada proceso con la GPU (nvidia-smi); vacío si no responde. Es lo que le toca a un paso, sin
    lo que ocupan el escritorio y los otros programas."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=10)
        return {int(pid): int(used)
                for pid, used in (line.split(",") for line in result.stdout.splitlines() if line.strip())}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def read_process_tree(root_pid: int) -> set[int]:
    """El proceso y todos sus descendientes (el paso y lo que lanza); solo el propio si ya no existe."""
    try:
        return {root_pid, *(child.pid for child in psutil.Process(root_pid).children(recursive=True))}
    except psutil.Error:
        return {root_pid}


def read_resident_mb(pid: int) -> int:
    """Memoria residente de un proceso en MB; 0 si ya no existe."""
    try:
        return psutil.Process(pid).memory_info().rss // BYTES_PER_MB
    except psutil.Error:
        return 0


def read_peak_resident_mb() -> int:
    """Pico de memoria residente de este proceso en MB: peak_wset en Windows, ru_maxrss donde existe `resource`
    (Linux y macOS), y la residente actual si no hay ninguno."""
    process = psutil.Process()
    if sys.platform == "win32":
        return process.memory_info().peak_wset // BYTES_PER_MB
    try:
        import resource
    except ImportError:
        return read_resident_mb(process.pid)
    units = MAX_RSS_BYTES_PER_UNIT.get(sys.platform, MAX_RSS_DEFAULT_BYTES_PER_UNIT)
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * units // BYTES_PER_MB


def read_step_usage(pid: int) -> tuple[int, int]:
    """VRAM y RAM en MB que usan ahora un paso (su proceso y los que lanzó): lo propio, sin el resto de la máquina."""
    tree = read_process_tree(pid)
    gpu = read_gpu_memory_by_pid()
    return sum(gpu.get(member, 0) for member in tree), sum(read_resident_mb(member) for member in tree)


def read_machine() -> Machine:
    return Machine(read_free_vram_mb() if device.has_gpu_driver() else None, read_available_ram_mb(),
                   device.physical_core_count())


def step_cost(stage: str, is_gpu_resource: bool, is_on_cpu: bool, pass_size: int = MEGA_BASE_PASS_SIZE,
              observed: Mapping[str, ObservedPeak] | None = None) -> StepCost:
    """Lo que pide un paso. `is_gpu_resource`: es de IA (el recurso GPU de la cola); `is_on_cpu`: va a correr en CPU
    (sin GPU o con "solo CPU"), donde pide hilos y RAM en lugar de VRAM."""
    if not is_gpu_resource:
        return CPU_STEP_COST
    if not is_on_cpu:
        if stage not in GPU_STEP_COSTS:
            return StepCost(vram_mb=NEEDED_VRAM_FALLBACK_MB, ram_mb=DEFAULT_CPU_AI_RAM_MB)
        return _gpu_cost_with_mega_extra(stage, pass_size, observed)
    return StepCost(ram_mb=CPU_AI_STEP_RAM_MB.get(stage, DEFAULT_CPU_AI_RAM_MB), cores=device.cpu_thread_count())



def pick_track_parts(machine: Machine, base_ram_mb: int) -> int:
    """Cuántas partes de CPU de transcribe-tracks corren a la par: las que caben en los núcleos físicos (un motor de
    CPU ya usa varios hilos) y en la RAM disponible, entre 1 y MAX_TRACK_PARTS."""
    by_cores = machine.physical_cores // CORES_PER_CPU_JOB
    by_ram = (machine.free_ram_mb - RAM_MARGIN_MB - base_ram_mb) // TRACK_PART_RAM_MB
    return max(1, min(MAX_TRACK_PARTS, by_cores, by_ram))


def gpu_step_cost(stage: str, observed: Mapping[str, ObservedPeak] | None = None) -> StepCost:
    """Costo de un paso de IA en la GPU: el mayor entre la tabla medida y el pico real observado en esta máquina
    (zapada.runtime.observed_costs). Sin `observed` lo lee de la caché de la app."""
    table = GPU_STEP_COSTS[stage]
    peak = (read_observed_peaks() if observed is None else observed).get(stage)
    if peak is None:
        return table
    return StepCost(vram_mb=max(table.vram_mb, peak.vram_mb), ram_mb=max(table.ram_mb, peak.ram_mb))


def mega_extra_vram_mb(pass_size: int) -> int:
    """VRAM que suman las ranuras de máscara por encima de las 8 base."""
    return max(0, pass_size - MEGA_BASE_PASS_SIZE) * MEGA_SLOT_VRAM_MB


def _gpu_cost_with_mega_extra(stage: str, pass_size: int, observed: Mapping[str, ObservedPeak] | None) -> StepCost:
    cost = gpu_step_cost(stage, observed)
    if stage != MEGA_STAGE:
        return cost
    return StepCost(cost.vram_mb + mega_extra_vram_mb(pass_size), cost.ram_mb)


def vram_needed_mb(stage: str, pass_size: int = MEGA_BASE_PASS_SIZE,
                   observed: Mapping[str, ObservedPeak] | None = None) -> int:
    """VRAM que pide un paso de IA en la GPU, la misma cifra con la que la cola decide arrancarlo y con la que el
    motor se niega a empezar sin memoria. El Mega suma sus ranuras de más (`pass_size`)."""
    return _gpu_cost_with_mega_extra(stage, pass_size, observed).vram_mb


def _fixed_mega_pass_size() -> int | None:
    """The pass size forced by ZAPADA_MEGA_PASS_SIZE, or None when unset or not a whole number (a typo must not
    take the queue down: it is logged and ignored)."""
    value = os.environ.get(MEGA_PASS_SIZE_ENV)
    if not value:
        return None
    try:
        return max(1, int(value))
    except ValueError:
        logger.warning("%s=%r is not a whole number: ignored", MEGA_PASS_SIZE_ENV, value)
        return None


def pick_mega_pass_size(available_vram_mb: int | None) -> int:
    """Cabezas por pasada del Mega: las 8 base más las ranuras que caben en `available_vram_mb`, la VRAM que de
    verdad le queda a este paso (libre según la lectura menos lo que ya reservaron los pasos recién arrancados).
    Sin lectura de VRAM (CPU) valen las 8. ZAPADA_MEGA_PASS_SIZE lo fija a mano (el modo manual lo usa)."""
    fixed = _fixed_mega_pass_size()
    if fixed is not None:
        return fixed
    if available_vram_mb is None:
        return MEGA_BASE_PASS_SIZE
    spare = available_vram_mb - vram_needed_mb(MEGA_STAGE) - VRAM_MARGIN_MB
    return max(MEGA_BASE_PASS_SIZE, min(MEGA_MAX_PASS_SIZE, MEGA_BASE_PASS_SIZE + spare // MEGA_SLOT_VRAM_MB))


def mega_pass_size_for_queue(machine: Machine, running: Iterable[RunningStep]) -> int:
    """Cabezas por pasada con las que la cola arranca el Mega: la VRAM libre menos lo que los pasos en marcha todavía
    no mostraron en la lectura (los recién arrancados), para no apropiarse de lo que otro paso va a ocupar."""
    if machine.free_vram_mb is None:
        return MEGA_BASE_PASS_SIZE
    reserved_vram, _, _ = _reserved(running)
    return pick_mega_pass_size(machine.free_vram_mb - reserved_vram)


def _reserved(running: Iterable[RunningStep]) -> tuple[int, int, int]:
    """VRAM, RAM y núcleos que los pasos en curso ya tienen comprometidos. La memoria de un paso viejo ya está en las
    lecturas de la máquina; la de uno recién arrancado todavía no."""
    vram = ram = cores = 0
    for step in running:
        cores += step.cost.cores
        if step.age_seconds < RAMP_SECONDS:
            vram += step.cost.vram_mb
            ram += step.cost.ram_mb
    return vram, ram, cores


def gpu_lock_file(environ: Mapping[str, str] | None = None) -> Path:
    """The GPU lock file: the one in ZAPADA_GPU_LOCK, otherwise gpu.lock in the cache folder."""
    environ = os.environ if environ is None else environ
    configured = environ.get(GPU_LOCK_VARIABLE)
    if configured:
        return Path(configured)
    return locations.resolve(locations.CACHE, environ) / GPU_LOCK_NAME


def has_room(cost: StepCost, is_gpu_resource: bool, running: list[RunningStep], read_machine_now: Callable[[], Machine],
             setting: ParallelSetting, is_cpu_transcription_running: bool) -> bool:
    """Si un paso con ese costo puede arrancar ahora. Manual: los cupos fijos (1 de CPU mientras una transcripción
    de IA corre en CPU). Automático: entra en la VRAM libre, la RAM disponible y los núcleos que quedan; siempre
    arranca el primero de su recurso, para que la cola nunca se trabe (el motor avisa con su error si no hay
    memoria)."""
    same_resource = [step for step in running if step.is_gpu_resource == is_gpu_resource]
    if not setting.is_automatic:
        if is_gpu_resource:
            slots = setting.gpu_jobs
        else:
            slots = MAX_CPU_JOBS_BESIDE_CPU_TRANSCRIPTION if is_cpu_transcription_running else setting.cpu_jobs
        return len(same_resource) < slots
    if not same_resource:
        return True
    machine = read_machine_now()
    vram, ram, cores = _reserved(running)
    if cost.vram_mb and (machine.free_vram_mb is None or machine.free_vram_mb - vram < cost.vram_mb + VRAM_MARGIN_MB):
        return False
    if machine.free_ram_mb - ram < cost.ram_mb + RAM_MARGIN_MB:
        return False
    return cores + cost.cores <= machine.physical_cores
