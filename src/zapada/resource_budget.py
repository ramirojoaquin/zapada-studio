"""Presupuesto de recursos de la cola de trabajos: cuántos pasos caben a la vez en esta máquina.

Cada paso del pipeline pide una VRAM, una RAM y unos núcleos (de las mediciones de docs/app.md, "Recursos por paso",
con margen). La cola arranca un paso solo si lo que pide entra en lo que la máquina tiene libre en ese momento:
VRAM libre según nvidia-smi (sin cargar torch), RAM disponible según /proc/meminfo y núcleos físicos. Lo que ya usan
otros procesos (el escritorio, otras sesiones) no está disponible: se lee de la máquina, no se supone. Sin Qt ni
torch, para que lo importen la app y las pruebas.

Un paso recién arrancado todavía no cargó su modelo, así que la lectura de memoria libre no lo refleja: durante
RAMP_SECONDS se le reserva lo que pide. Pasado ese tiempo ya está en la lectura.
"""
from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from zapada import device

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
# Cuánto tarda un paso recién arrancado en reflejarse en la memoria libre (carga de modelo y primeras pasadas).
RAMP_SECONDS = 45.0
# Variable con la que el modo manual fija las cabezas por pasada del Mega a las 8 de siempre (el automático las calcula).
MEGA_PASS_SIZE_ENV = "ZAPADA_MEGA_PASS_SIZE"
MANUAL_MEGA_PASS_SIZE = 8
# Partes de CPU de transcribe-tracks a la vez: el modo manual fija las 3 de siempre (tracks_transcription.
# CPU_PARALLEL_PARTS); el automático las calcula con pick_track_parts y las pasa en esta variable.
TRACK_PARTS_ENV = "ZAPADA_TRACK_PARTS"
MANUAL_TRACK_PARTS = 3
MAX_TRACK_PARTS = 6
# RAM que suma cada parte de CPU en marcha (SwiftF0, Basic Pitch, golpes) sobre la base del paso.
TRACK_PART_RAM_MB = 600
MEMINFO = Path("/proc/meminfo")


@dataclass(frozen=True)
class StepCost:
    """Lo que pide un paso: VRAM (0 en CPU), RAM pico y núcleos físicos que ocupa."""

    vram_mb: int = 0
    ram_mb: int = 0
    cores: int = 0


# Pasos de IA en la GPU: pico medido sobre un recorte de 60 s (docs/app.md, "Recursos por paso") más margen.
GPU_STEP_COSTS: dict[str, StepCost] = {
    # En el peor caso (el tramo dudoso se separa con BS-Roformer-SW); con CLAP claro no pasa de unos MB.
    "detect-mode": StepCost(vram_mb=3100, ram_mb=2400),
    "separate-stems": StepCost(vram_mb=3100, ram_mb=2400),
    "separate-vocals": StepCost(vram_mb=4000, ram_mb=1800),
    "separate-drums": StepCost(vram_mb=1600, ram_mb=1800),
    "transcribe-tracks": StepCost(vram_mb=1600, ram_mb=2200),
    "separate-others": StepCost(vram_mb=3000, ram_mb=2200),
    "lyrics": StepCost(vram_mb=3800, ram_mb=4500),
    "transcribe-audio": StepCost(vram_mb=1600, ram_mb=2200),
    "transcribe-piano-stem": StepCost(vram_mb=1600, ram_mb=2200),
    "transcribe-track": StepCost(vram_mb=1600, ram_mb=2200),
}
# VRAM que se pide a un paso de IA que no figura arriba.
NEEDED_VRAM_FALLBACK_MB = 4200
# El resto de los pasos (CPU): RAM típica y núcleos.
CPU_STEP_COST = StepCost(ram_mb=1500, cores=CORES_PER_CPU_JOB)
# Un paso de IA que corre en CPU: sus hilos (device.cpu_thread_count) y la RAM medida en CPU (docs/app.md).
# RAM pico medida de cada paso de IA con ZAPADA_DEVICE=cpu (excerpt de 60 s)
CPU_AI_STEP_RAM_MB: dict[str, int] = {
    "detect-mode": 1400, "separate-stems": 2700, "separate-vocals": 3300, "separate-drums": 3300, "transcribe-tracks": 1800, "separate-others": 3200,
    "lyrics": 5800, "transcribe-audio": 1800, "transcribe-piano-stem": 1800, "transcribe-track": 1800,
}
DEFAULT_CPU_AI_RAM_MB = 4000


@dataclass(frozen=True)
class Machine:
    """Lo libre ahora: VRAM (None si no hay GPU NVIDIA que responda), RAM disponible y núcleos físicos."""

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


def read_free_vram_mb() -> int | None:
    """Memoria libre de la GPU 0 según nvidia-smi; None si no hay GPU NVIDIA que responda."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=10)
        return int(result.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def read_available_ram_mb(meminfo: Path = MEMINFO) -> int:
    """MemAvailable de /proc/meminfo en MB (lo que se puede pedir sin empujar al sistema a la swap)."""
    for line in meminfo.read_text(encoding="ascii").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise ValueError(f"{meminfo} no informa MemAvailable")


def read_machine() -> Machine:
    return Machine(read_free_vram_mb() if device.has_nvidia_driver() else None, read_available_ram_mb(),
                   device.physical_core_count())


def step_cost(stage: str, is_gpu_resource: bool, is_on_cpu: bool) -> StepCost:
    """Lo que pide un paso. `is_gpu_resource`: es de IA (el recurso GPU de la cola); `is_on_cpu`: va a correr en CPU
    (sin GPU NVIDIA o con "solo CPU"), donde pide hilos y RAM en lugar de VRAM."""
    if not is_gpu_resource:
        return CPU_STEP_COST
    gpu_cost = GPU_STEP_COSTS.get(stage, StepCost(vram_mb=NEEDED_VRAM_FALLBACK_MB, ram_mb=DEFAULT_CPU_AI_RAM_MB))
    if not is_on_cpu:
        return gpu_cost
    return StepCost(ram_mb=CPU_AI_STEP_RAM_MB.get(stage, DEFAULT_CPU_AI_RAM_MB), cores=device.cpu_thread_count())



def pick_track_parts(machine: Machine, base_ram_mb: int) -> int:
    """Cuántas partes de CPU de transcribe-tracks corren a la par: las que caben en los núcleos físicos (un motor de
    CPU ya usa varios hilos) y en la RAM disponible, entre 1 y MAX_TRACK_PARTS."""
    by_cores = machine.physical_cores // CORES_PER_CPU_JOB
    by_ram = (machine.free_ram_mb - RAM_MARGIN_MB - base_ram_mb) // TRACK_PART_RAM_MB
    return max(1, min(MAX_TRACK_PARTS, by_cores, by_ram))


def vram_needed_mb(stage: str) -> int:
    """VRAM que pide un paso de IA en la GPU, la misma cifra con la que la cola decide arrancarlo y con la que el
    motor se niega a empezar sin memoria."""
    return GPU_STEP_COSTS[stage].vram_mb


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


def has_room(cost: StepCost, is_gpu_resource: bool, running: list[RunningStep], read_machine_now: Callable[[], Machine],
             setting: ParallelSetting, is_cpu_transcription_running: bool) -> bool:
    """Si un paso con ese costo puede arrancar ahora. Manual: los cupos fijos (1 de CPU mientras una transcripción
    de IA corre en CPU). Automático: entra en la VRAM libre, la RAM disponible y los núcleos que quedan; siempre
    arranca el primero de su recurso, para que la cola nunca se trabe (el motor avisa con su error si no hay memoria)."""
    same_resource = [step for step in running if step.is_gpu_resource == is_gpu_resource]
    if not setting.is_automatic:
        slots = setting.gpu_jobs if is_gpu_resource else (1 if is_cpu_transcription_running else setting.cpu_jobs)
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
