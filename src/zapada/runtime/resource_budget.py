"""Resource budget of the job queue: how many steps fit at once on this machine.

Each pipeline step asks for some VRAM, some RAM and some cores (from the measurements in docs/app.md, "Resources per
step", with margin). The queue starts a step only if what it asks for fits in what the machine has free at that
moment: free VRAM according to torch if the process already has it or according to nvidia-smi and rocm-smi (the app
does not load torch), available RAM according to psutil and physical cores. What other processes already use (the
desktop, other programs) is not available: it is read from the machine, not assumed. Without Qt or torch, so the app
and the tests can import it.

A running step keeps its expected peak reserved for its whole run, not only while it starts: the free reading already
holds what it uses now, so what is reserved is the rest of its peak (the peak minus its own sampled use). A step that
uses less now than it will (the lyrics free Whisper and then load the alignment model, the Mega between passes) never
leaves that memory to a step admitted later. A step whose own use cannot be sampled (no sample yet, or VRAM on a GPU
without per-process readings) keeps the whole peak reserved for RAMP_SECONDS and none after: by then its memory is in
the reading.
"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from zapada.errors import is_gpu_memory_exception
from zapada.runtime import device, locations
from zapada.runtime.observed_costs import ObservedPeak, read_observed_peaks
from zapada.runtime.processes import hidden_window_options
from zapada.works.stages import TRACKS_ANALYSIS_STAGE

logger = logging.getLogger(__name__)

# File lock that tests, measurements and benches take around a GPU run (a flock, so the `flock` command shares it).
GPU_LOCK_VARIABLE = "ZAPADA_GPU_LOCK"
GPU_LOCK_NAME = "gpu.lock"

AUTOMATIC = "automatic"
MANUAL = "manual"
PARALLEL_MODES = (AUTOMATIC, MANUAL)
# Slots of the default manual rule (the usual ones) and their caps in Settings.
DEFAULT_MANUAL_GPU_JOBS = 1
DEFAULT_MANUAL_CPU_JOBS = 3
MAX_MANUAL_GPU_JOBS = 8
MAX_MANUAL_CPU_JOBS = 12
# Cushions left free in automatic mode.
VRAM_MARGIN_MB = 256
RAM_MARGIN_MB = 2048
# A CPU step (ffmpeg, spectrogram, score) occupies some physical cores; an AI step on the GPU hardly uses CPU.
CORES_PER_CPU_JOB = 4
# Manual mode: CPU jobs that run beside an AI transcription on the CPU, which already takes the cores.
MAX_CPU_JOBS_BESIDE_CPU_TRANSCRIPTION = 1
# How long a step that has just started takes to show in the free memory (model load and first passes).
RAMP_SECONDS = 45.0
# Variable with which manual mode pins the Mega's heads per pass to the usual 8 (automatic mode computes them).
MEGA_PASS_SIZE_ENV = "ZAPADA_MEGA_PASS_SIZE"
MANUAL_MEGA_PASS_SIZE = 8
# Ceiling of heads per pass a retry after running out of memory leaves (the queue passes it); it caps everything else.
MEGA_PASS_LIMIT_ENV = "ZAPADA_MEGA_PASS_LIMIT"
# File where the queue raises, while the Mega runs, the most heads per pass it may take: when another AI step ends the
# queue writes there what the Mega can now have, and the engine reads it before each pass (`mega_pass_ceiling`).
MEGA_PASS_CEILING_FILE_ENV = "ZAPADA_MEGA_PASS_CEILING_FILE"
MEGA_STAGE = "separate-others"
MEGA_HEAD_COUNT = 53
MEGA_MIN_PASS_SIZE = 1
MEGA_BASE_PASS_SIZE = 8
MEGA_MAX_PASS_SIZE = MEGA_HEAD_COUNT
# VRAM of a Mega pass (separate-others) by its heads, per process as nvidia-smi shows it (torch's pool plus the CUDA
# context), measured with scripts/measure-mega-passes.py on an RTX 3070 (docs/app.md, "Mega using the free VRAM"). The
# blocks of audio go in one at a time and always have the model's length (20 s), so it does not depend on the song's
# duration. Two regimes, and the peak is the higher one: up to about 6 heads the shared trunk's activations dominate
# (MEGA_TRUNK_VRAM_MB plus MEGA_TRUNK_HEAD_VRAM_MB per head: the weights of each head and a little more); from 7 heads
# on each head's mask, its complex product and its iSTFT for the block (about 145 MB allocated, 180 MB in the card
# with the allocator's rounding, weights included) stack on MEGA_HEADS_BASE_VRAM_MB. Every measured peak is at or
# under this shape, by at most 32 MB (1 head 1354 MB, 8 heads 1878, 18 heads 3670, 27 heads 5278; a run of all its
# passes peaks the same as its first pass).
MEGA_TRUNK_VRAM_MB = 1310
MEGA_TRUNK_HEAD_VRAM_MB = 44
MEGA_HEADS_BASE_VRAM_MB = 450
MEGA_HEAD_VRAM_MB = 180
# On the CPU there is no VRAM to run out of and every pass repeats the whole trunk, which is almost all of the time
# (20 s of audio, 8 heads 55.5 s and 27 heads 63.0 s), so the pass takes as many heads as the RAM leaves: the 53
# heads in one pass instead of 7 passes of 8. Each head holds its channels of the audio as float32 until the pass
# ends, and the writing and measuring of the heads copies it once more.
MEGA_CPU_HEAD_RAM_FACTOR = 1.5
MEGA_CPU_RAM_MARGIN_MB = 1000
# RAM of a Mega pass on a GPU: each head's result stays in RAM as float32 over the audio plus the 20 s of padding the
# blocks add (MEGA_PADDING_SECONDS), 1.14 times that in a single pass (276 s song: 119 MB per head against 105 MB of
# padded audio), and the heads of the previous pass are still being written while the next runs, so two passes are in
# RAM at once: MEGA_GPU_HEAD_RAM_FACTOR. The step's own base (torch, the mix, the model's reader) was 1800 MB.
MEGA_PADDING_SECONDS = 20
MEGA_GPU_HEAD_RAM_FACTOR = 2.3
MEGA_GPU_BASE_RAM_MB = 2000
MEGA_SAMPLE_RATE = 44100
# How long a step waits for VRAM held by the app's other steps before deciding it does not fit, and how often it looks.
FIT_WAIT_SECONDS = 60.0
FIT_POLL_SECONDS = 5.0
# CPU parts of transcribe-tracks at once: manual mode pins the usual 3 (tracks_transcription.CPU_PARALLEL_PARTS);
# automatic mode computes them with pick_track_parts and passes them in this variable.
TRACK_PARTS_ENV = "ZAPADA_TRACK_PARTS"
MANUAL_TRACK_PARTS = 3
MAX_TRACK_PARTS = 6
# RAM each running CPU part adds (SwiftF0, Basic Pitch, hits) on top of the step's base.
TRACK_PART_RAM_MB = 600
BYTES_PER_MB = 1 << 20
# ru_maxrss: kilobytes on Linux, bytes on macOS.
MAX_RSS_BYTES_PER_UNIT = {"darwin": 1}
MAX_RSS_DEFAULT_BYTES_PER_UNIT = 1024
GPU_QUERY_TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class StepCost:
    """What a step asks for: VRAM (0 on CPU), peak RAM and physical cores it occupies."""

    vram_mb: int = 0
    ram_mb: int = 0
    cores: int = 0


# AI steps on the GPU: per-process peak measured on whole songs of 3, 5 and 8 min (docs/app.md, "Resources per step")
# plus margin. VRAM does not depend on the duration (blocks go in one at a time); RAM does, and the 8 min one goes
# here. lyrics and the transcriptions stay with the 60 s cut until measured whole (the queue learns the real one).
GPU_STEP_COSTS: dict[str, StepCost] = {
    "separate-stems": StepCost(vram_mb=2600, ram_mb=4400),
    "separate-vocals": StepCost(vram_mb=3300, ram_mb=2600),
    "separate-drums": StepCost(vram_mb=1300, ram_mb=3000),
    "transcribe-tracks": StepCost(vram_mb=1800, ram_mb=3000),
    # The Mega's VRAM is that of a pass of the 8 base heads (its shape by heads per pass is mega_pass_vram_mb).
    "separate-others": StepCost(vram_mb=MEGA_HEADS_BASE_VRAM_MB + MEGA_BASE_PASS_SIZE * MEGA_HEAD_VRAM_MB,
                                ram_mb=4600),
    "lyrics": StepCost(vram_mb=3800, ram_mb=4500),
    "transcribe-piano-stem": StepCost(vram_mb=1600, ram_mb=2200),
    "transcribe-track": StepCost(vram_mb=1800, ram_mb=3000),
}
# VRAM of the memory-saving way of running a step: half precision for the Roformers (measured with 40 s of audio on an
# RTX 3070, torch reserved peak, fp32 against native fp16: the 6 stems model 2122 to 1682 MB, the karaoke 2738 to
# 1838 MB, with outputs equal to the fp32 ones within 30 dB or better), and batches of 1 for the lyrics (an estimate:
# Whisper's weights are most of it, not measured). The table minus the saving: 2600 - 440 (2200), 3300 - 900,
# 3800 - 500. The drum model gives the same peak in half precision (719 MB allocated both ways), so it has no
# lighter way, and neither do the transcriptions. A step not listed here asks for the same in both.
REDUCED_GPU_STEP_VRAM_MB: dict[str, int] = {
    "separate-stems": 2200,
    "separate-vocals": 2400,
    "lyrics": 3300,
}
# VRAM asked of an AI step that is not listed above.
NEEDED_VRAM_FALLBACK_MB = 4200
# The rest of the steps (CPU): typical RAM and cores.
CPU_STEP_COST = StepCost(ram_mb=1500, cores=CORES_PER_CPU_JOB)
# analyze-tracks computes one track per worker process, as many as CPU threads (device.cpu_thread_count); each worker
# peaked at about 600 MB with 8 minutes of stereo audio (8 tracks, docs/app.md, "Spectrogram of a track").
TRACKS_ANALYSIS_WORKER_RAM_MB = 650
# An AI step that runs on CPU: its threads (device.cpu_thread_count) and the RAM measured on CPU (docs/app.md).
# Peak RAM measured for each AI step with ZAPADA_DEVICE=cpu (60 s excerpt)
CPU_AI_STEP_RAM_MB: dict[str, int] = {
    "separate-stems": 2700, "separate-vocals": 3300, "separate-drums": 3300,
    "transcribe-tracks": 3000, "separate-others": 3200,
    "lyrics": 5800, "transcribe-piano-stem": 1800, "transcribe-track": 3000,
}
DEFAULT_CPU_AI_RAM_MB = 4000
# Steps that read or write a lot on the disk: the download and video proxy, the spectrogram tiles of every track,
# and the 53 Mega heads with their folded tracks. At most MAX_DISK_HEAVY_JOBS of them run at once, so
# they do not fight for the same disk (the AI and CPU slots alone would let all of them start together).
DISK_HEAVY_STAGES = frozenset({"fetch", "analyze-tracks", "separate-others"})
MAX_DISK_HEAVY_JOBS = 2
# GPU separations that run one after the other on the card, each with the card to itself: side by side both slow down
# more than they gain (docs/app.md, "One separation at a time").
ONE_AT_A_TIME_GPU_STAGES = frozenset({"separate-vocals", "separate-others"})


@dataclass(frozen=True)
class Machine:
    """What is free now: VRAM (None if no GPU responds), available RAM and physical cores."""

    free_vram_mb: int | None
    free_ram_mb: int
    physical_cores: int


@dataclass(frozen=True)
class ParallelSetting:
    """Settings option: automatic according to the machine, or fixed GPU and CPU slots."""

    mode: str = AUTOMATIC
    gpu_jobs: int = DEFAULT_MANUAL_GPU_JOBS
    cpu_jobs: int = DEFAULT_MANUAL_CPU_JOBS

    @property
    def is_automatic(self) -> bool:
        return self.mode == AUTOMATIC


MANUAL_DEFAULT = ParallelSetting(MANUAL)


@dataclass(frozen=True)
class RunningStep:
    """A step that is already running: its expected peak (`cost`), how many seconds ago it started and its own VRAM and
    RAM use in the last sample (None while it has not been sampled)."""

    cost: StepCost
    is_gpu_resource: bool
    age_seconds: float
    used_vram_mb: int | None = None
    used_ram_mb: int | None = None


def read_nvidia_vram_mb() -> tuple[int, int] | None:
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=GPU_QUERY_TIMEOUT_SECONDS,
                                **hidden_window_options())
        free, total = (int(value) for value in result.stdout.strip().splitlines()[0].split(","))
        return free, total
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def read_amd_vram_mb() -> tuple[int, int] | None:
    """(free, total) of AMD GPU 0 according to rocm-smi, which reports total and used bytes."""
    try:
        result = subprocess.run(["rocm-smi", "--showmeminfo", "vram", "--json"],
                                capture_output=True, text=True, check=True, timeout=GPU_QUERY_TIMEOUT_SECONDS,
                                **hidden_window_options())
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
    """(free, total) in MB of GPU 0; None if there is no GPU or it cannot be measured. It is the only VRAM query: the
    queue and the engines use it. A process that already loaded torch (the engines) asks torch, which works for
    NVIDIA, AMD and Intel; the app, which cannot import it, uses the vendor tool (nvidia-smi, rocm-smi). Where there
    is no tool (Intel) the app has no reading and the queue runs one AI step at a time; an engine that does not have
    torch loaded yet imports it with `can_import_torch`. When the GPU is so full that torch cannot even open its
    context to ask (a CUDA "out of memory"), the vendor tool answers instead, so a step can wait for the memory."""
    torch = sys.modules.get("torch")
    backend = device.installed_backend()
    read_vendor_vram_mb = {device.CUDA: read_nvidia_vram_mb, device.ROCM: read_amd_vram_mb}.get(backend, lambda: None)
    if torch is not None:
        try:
            return read_torch_vram_mb(torch)
        except RuntimeError as error:
            if not is_gpu_memory_exception(error):
                raise
            logger.warning("torch cannot read the free VRAM while the GPU is full (%s); asking the vendor tool", error)
            return read_vendor_vram_mb()
    reading = read_vendor_vram_mb()
    if reading is None and can_import_torch and backend in device.GPU_BACKENDS:
        import torch as imported_torch
        return read_torch_vram_mb(imported_torch)
    return reading


def read_free_vram_mb(can_import_torch: bool = False) -> int | None:
    """Free memory of GPU 0 in MB; None if no GPU responds (see `read_vram_mb`)."""
    reading = read_vram_mb(can_import_torch)
    return None if reading is None else reading[0]


def read_available_ram_mb() -> int:
    """RAM that can be requested without pushing the system into swap, in MB (MemAvailable on Linux; psutil's
    equivalent on Windows and macOS)."""
    return psutil.virtual_memory().available // BYTES_PER_MB


def read_gpu_memory_by_pid() -> dict[int, int]:
    """VRAM in MB used by each process on the GPU (nvidia-smi); empty if it does not respond. It is what belongs to a
    step, without what the desktop and the other programs occupy."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=10, **hidden_window_options())
        return {int(pid): int(used)
                for pid, used in (line.split(",") for line in result.stdout.splitlines() if line.strip())}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def read_process_tree(root_pid: int) -> set[int]:
    """The process and all its descendants (the step and what it launches); only itself if it no longer exists."""
    try:
        return {root_pid, *(child.pid for child in psutil.Process(root_pid).children(recursive=True))}
    except psutil.Error:
        return {root_pid}


def read_resident_mb(pid: int) -> int:
    """Resident memory of a process in MB; 0 if it no longer exists."""
    try:
        return psutil.Process(pid).memory_info().rss // BYTES_PER_MB
    except psutil.Error:
        return 0


def read_peak_resident_mb() -> int:
    """Peak resident memory of this process in MB: peak_wset on Windows, ru_maxrss where `resource` exists (Linux and
    macOS), and the current resident one if there is neither."""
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
    """VRAM and RAM in MB a step (its process and the ones it launched) uses now: its own, without the rest of the
    machine."""
    tree = read_process_tree(pid)
    gpu = read_gpu_memory_by_pid()
    return sum(gpu.get(member, 0) for member in tree), sum(read_resident_mb(member) for member in tree)


def read_machine() -> Machine:
    return Machine(read_free_vram_mb() if device.has_gpu_driver() else None, read_available_ram_mb(),
                   device.physical_core_count())


def step_cost(stage: str, is_gpu_resource: bool, is_on_cpu: bool, pass_size: int = MEGA_BASE_PASS_SIZE,
              observed: Mapping[str, ObservedPeak] | None = None, is_reduced: bool = False) -> StepCost:
    """What a step asks for. `is_gpu_resource`: it is an AI step (the queue's GPU resource); `is_on_cpu`: it will run
    on CPU (without GPU or with "CPU only"), where it asks for threads and RAM instead of VRAM; `is_reduced`: it runs
    its memory-saving way (`REDUCED_GPU_STEP_VRAM_MB`)."""
    if not is_gpu_resource:
        if stage == TRACKS_ANALYSIS_STAGE:
            workers = device.cpu_thread_count()
            return StepCost(ram_mb=TRACKS_ANALYSIS_WORKER_RAM_MB * workers, cores=workers)
        return CPU_STEP_COST
    if not is_on_cpu:
        if stage not in GPU_STEP_COSTS:
            return StepCost(vram_mb=NEEDED_VRAM_FALLBACK_MB, ram_mb=DEFAULT_CPU_AI_RAM_MB)
        cost = _gpu_cost_with_mega_extra(stage, pass_size, observed)
        reduced_mb = reduced_vram_mb(stage)
        if is_reduced and reduced_mb is not None:
            return StepCost(min(cost.vram_mb, reduced_mb), cost.ram_mb)
        return cost
    return StepCost(ram_mb=CPU_AI_STEP_RAM_MB.get(stage, DEFAULT_CPU_AI_RAM_MB), cores=device.cpu_thread_count())



def pick_track_parts(machine: Machine, base_ram_mb: int) -> int:
    """How many CPU parts of transcribe-tracks run in parallel: those that fit in the physical cores (a CPU engine
    already uses several threads) and in the available RAM, between 1 and MAX_TRACK_PARTS."""
    by_cores = machine.physical_cores // CORES_PER_CPU_JOB
    by_ram = (machine.free_ram_mb - RAM_MARGIN_MB - base_ram_mb) // TRACK_PART_RAM_MB
    return max(1, min(MAX_TRACK_PARTS, by_cores, by_ram))


def gpu_step_cost(stage: str, observed: Mapping[str, ObservedPeak] | None = None) -> StepCost:
    """Cost of an AI step on the GPU: the larger of the measured table and the real peak observed on this machine
    (zapada.runtime.observed_costs). Without `observed` it reads it from the app's cache."""
    table = GPU_STEP_COSTS[stage]
    peak = (read_observed_peaks() if observed is None else observed).get(stage)
    if peak is None:
        return table
    return StepCost(vram_mb=max(table.vram_mb, peak.vram_mb), ram_mb=max(table.ram_mb, peak.ram_mb))


def mega_pass_vram_mb(pass_size: int) -> int:
    """VRAM of a Mega pass of `pass_size` heads on the GPU, per process (the measured shape, see MEGA_TRUNK_VRAM_MB):
    the trunk's activations or the heads' ones, whichever is higher."""
    return max(MEGA_TRUNK_VRAM_MB + pass_size * MEGA_TRUNK_HEAD_VRAM_MB,
               MEGA_HEADS_BASE_VRAM_MB + pass_size * MEGA_HEAD_VRAM_MB)


def mega_extra_vram_mb(pass_size: int) -> int:
    """VRAM a pass of `pass_size` heads needs beyond one of the 8 base heads (negative below 8): how the observed
    peaks, always stored as the 8 base heads, convert to and from any pass size."""
    return mega_pass_vram_mb(pass_size) - mega_pass_vram_mb(MEGA_BASE_PASS_SIZE)


def _gpu_cost_with_mega_extra(stage: str, pass_size: int, observed: Mapping[str, ObservedPeak] | None) -> StepCost:
    """The step's cost; for the Mega the measured shape at `pass_size` plus what this machine showed above it with the
    8 base heads (the observed peak is the correction, never a reduction)."""
    cost = gpu_step_cost(stage, observed)
    if stage != MEGA_STAGE:
        return cost
    return StepCost(cost.vram_mb + mega_extra_vram_mb(pass_size), cost.ram_mb)


def vram_needed_mb(stage: str, pass_size: int = MEGA_BASE_PASS_SIZE,
                   observed: Mapping[str, ObservedPeak] | None = None) -> int:
    """VRAM an AI step on the GPU asks for, the same figure the queue uses to decide to start it and the engine uses to
    refuse to start without memory. The Mega's depends on its heads per pass (`pass_size`)."""
    return _gpu_cost_with_mega_extra(stage, pass_size, observed).vram_mb


def even_mega_pass_size(heads: int, widest: int) -> int:
    """The heads per pass that split `heads` evenly into the fewest passes of at most `widest` heads: 53 heads at most
    25 per pass are 3 passes of 18, not 25, 25 and 3 (the same passes, with less memory)."""
    heads = max(1, heads)
    passes = math.ceil(heads / max(1, min(widest, heads)))
    return math.ceil(heads / passes)


def _read_pass_size_env(name: str) -> int | None:
    """A pass size set in the environment variable `name`, or None when unset or not a whole number (a typo must not
    take the queue down: it is logged and ignored)."""
    value = os.environ.get(name)
    if not value:
        return None
    try:
        return max(1, int(value))
    except ValueError:
        logger.warning("%s=%r is not a whole number: ignored", name, value)
        return None


def _fixed_mega_pass_size() -> int | None:
    """The pass size the queue asked for (ZAPADA_MEGA_PASS_SIZE), capped by a retry's limit (ZAPADA_MEGA_PASS_LIMIT)."""
    fixed, limit = _read_pass_size_env(MEGA_PASS_SIZE_ENV), _read_pass_size_env(MEGA_PASS_LIMIT_ENV)
    if fixed is None or limit is None:
        return fixed if limit is None else limit
    return min(fixed, limit)


def read_mega_pass_allowance(path: Path) -> int | None:
    """The heads per pass the queue allows the running Mega now (the file of MEGA_PASS_CEILING_FILE_ENV), or None if
    the file is missing or does not hold a whole number (the queue may be replacing it: the previous ceiling holds)."""
    try:
        return max(1, int(path.read_text(encoding="utf-8").strip()))
    except (OSError, ValueError) as error:
        logger.warning("The Mega's pass ceiling in %s could not be read (%s): the previous one holds", path, error)
        return None


def write_mega_pass_allowance(path: Path, pass_size: int) -> None:
    """Writes the heads per pass the queue allows the running Mega; replaced at once, so the engine never reads half."""
    staging = path.with_suffix(".tmp")
    staging.write_text(str(pass_size), encoding="utf-8")
    os.replace(staging, path)


def mega_pass_ceiling() -> int:
    """The most heads per pass the Mega may take for its next pass, read again before each one: the retry's limit when
    there is one, else what the queue allows it (its start size, raised in the ceiling file when another AI step
    ends) or the usual 8, whichever is more (a start narrowed by a busy card can grow back to 8 when the memory frees;
    above 8 only if the queue saw room for it, so it does not take what other steps reserved)."""
    limit = _read_pass_size_env(MEGA_PASS_LIMIT_ENV)
    if limit is not None:
        return limit
    allowed = _read_pass_size_env(MEGA_PASS_SIZE_ENV)
    allowance_file = os.environ.get(MEGA_PASS_CEILING_FILE_ENV)
    if allowance_file:
        allowed = max(allowed or MEGA_MIN_PASS_SIZE, read_mega_pass_allowance(Path(allowance_file)) or 0)
    return max(MEGA_BASE_PASS_SIZE, allowed or MEGA_BASE_PASS_SIZE)


def refit_mega_pass_size(available_vram_mb: int, ceiling: int, observed: Mapping[str, ObservedPeak] | None = None,
                         heads: int = MEGA_HEAD_COUNT) -> int:
    """Heads for the next Mega pass, decided again before each pass for the `heads` still to separate: the even split
    into the fewest passes that fit in `available_vram_mb` (the free VRAM now plus what the Mega itself holds), never
    wider than `ceiling`. It grows when memory frees and shrinks when it is short."""
    return fit_mega_pass_size(available_vram_mb, observed, heads, ceiling)


def fit_mega_pass_size(available_vram_mb: int, observed: Mapping[str, ObservedPeak] | None = None,
                       heads: int = MEGA_HEAD_COUNT, ceiling: int = MEGA_MAX_PASS_SIZE) -> int:
    """Heads per pass for `heads` heads: the even split into the fewest passes (of at most `ceiling` heads) whose need
    plus the margin fits in `available_vram_mb` (53 heads: 1 pass of 53, 2 of 27, 3 of 18, 4 of 14...); a single
    head when not even that has the margin (the caller then checks whether it fits at all)."""
    heads = max(1, heads)
    widest = even_mega_pass_size(heads, ceiling)
    for passes in range(math.ceil(heads / widest), heads + 1):
        pass_size = math.ceil(heads / passes)
        if vram_needed_mb(MEGA_STAGE, pass_size, observed) + VRAM_MARGIN_MB <= available_vram_mb:
            return pass_size
    return MEGA_MIN_PASS_SIZE


def widest_mega_pass_size(available_vram_mb: int, observed: Mapping[str, ObservedPeak] | None = None) -> int:
    """The widest Mega pass whose need plus the margin fits in `available_vram_mb` (a single head when none does): the
    ceiling the queue allows a running Mega, which then splits the heads it has left evenly within it."""
    for pass_size in range(MEGA_MAX_PASS_SIZE, MEGA_MIN_PASS_SIZE, -1):
        if vram_needed_mb(MEGA_STAGE, pass_size, observed) + VRAM_MARGIN_MB <= available_vram_mb:
            return pass_size
    return MEGA_MIN_PASS_SIZE


def pick_mega_pass_size(available_vram_mb: int | None, observed: Mapping[str, ObservedPeak] | None = None) -> int:
    """Heads per Mega pass that fit in `available_vram_mb`, the VRAM this step really has left (free according to the
    reading minus what the just-started steps already reserved). Without a VRAM reading (CPU) the 8 apply.
    ZAPADA_MEGA_PASS_SIZE sets how many the queue asked for (manual mode asks for 8): it is a ceiling, never more than
    fits, so a step that starts with less memory than the queue saw scales down instead of refusing."""
    fixed = _fixed_mega_pass_size()
    if available_vram_mb is None:
        return MEGA_BASE_PASS_SIZE if fixed is None else fixed
    return fit_mega_pass_size(available_vram_mb, observed, ceiling=MEGA_MAX_PASS_SIZE if fixed is None else fixed)


def pick_cpu_mega_pass_size(available_ram_mb: int, audio_samples: int, channels: int = 2) -> int:
    """Heads per Mega pass on the CPU: as many as the RAM left after the step's own RAM (CPU_AI_STEP_RAM_MB) and a
    margin holds for an audio of `audio_samples` per channel, split evenly into the fewest passes (between 1 and the
    53 heads). ZAPADA_MEGA_PASS_SIZE is a ceiling, as on the GPU."""
    head_mb = max(1.0, audio_samples * channels * 4 * MEGA_CPU_HEAD_RAM_FACTOR / BYTES_PER_MB)
    room_mb = available_ram_mb - CPU_AI_STEP_RAM_MB[MEGA_STAGE] - MEGA_CPU_RAM_MARGIN_MB
    fitting = max(MEGA_MIN_PASS_SIZE, min(MEGA_MAX_PASS_SIZE, int(room_mb // head_mb)))
    fixed = _fixed_mega_pass_size()
    return even_mega_pass_size(MEGA_HEAD_COUNT, fitting if fixed is None else min(fixed, fitting))


def mega_ram_pass_limit(available_ram_mb: int, audio_samples: int, channels: int = 2) -> int:
    """The widest Mega pass on a GPU whose results fit in the RAM left after the step's base and a margin, for an audio
    of `audio_samples` per channel (a long song with a wide pass holds gigabytes: 53 heads of 5 min are about 12 GB),
    between 1 and the 53 heads."""
    padded_samples = audio_samples + MEGA_PADDING_SECONDS * MEGA_SAMPLE_RATE
    head_mb = max(1.0, padded_samples * channels * 4 * MEGA_GPU_HEAD_RAM_FACTOR / BYTES_PER_MB)
    room_mb = available_ram_mb - MEGA_GPU_BASE_RAM_MB - MEGA_CPU_RAM_MARGIN_MB
    return max(MEGA_MIN_PASS_SIZE, min(MEGA_MAX_PASS_SIZE, int(room_mb // head_mb)))


def reduced_vram_mb(stage: str) -> int | None:
    """VRAM of the memory-saving way of running `stage`, or None if it has no lighter way (the Mega scales its pass
    instead)."""
    return REDUCED_GPU_STEP_VRAM_MB.get(stage)


@dataclass(frozen=True)
class GpuFit:
    """How an AI step runs with the VRAM it has: `is_reduced` (memory-saving way), the Mega `pass_size`, the `needed_mb`
    of that way and whether it `fits`; when nothing fits it is the lightest way, whose need is what to report."""

    is_reduced: bool
    pass_size: int
    needed_mb: int
    fits: bool


def fit_gpu_step(stage: str, available_vram_mb: int, is_reduced_requested: bool = False,
                 observed: Mapping[str, ObservedPeak] | None = None) -> GpuFit:
    """Picks the way a GPU step runs in `available_vram_mb`: the normal one if it fits (unless the reduced one was
    asked for), then the reduced one, and for the Mega the widest pass that fits, down to a single head."""
    if stage == MEGA_STAGE:
        pass_size = fit_mega_pass_size(available_vram_mb, observed)
        needed = vram_needed_mb(stage, pass_size, observed)
        return GpuFit(is_reduced_requested or pass_size < MEGA_BASE_PASS_SIZE, pass_size, needed,
                      available_vram_mb >= needed)
    normal = vram_needed_mb(stage, observed=observed)
    reduced = reduced_vram_mb(stage)
    if reduced is None:
        return GpuFit(False, MEGA_BASE_PASS_SIZE, normal, available_vram_mb >= normal)
    reduced = min(reduced, normal)
    if not is_reduced_requested and available_vram_mb >= normal:
        return GpuFit(False, MEGA_BASE_PASS_SIZE, normal, True)
    return GpuFit(True, MEGA_BASE_PASS_SIZE, reduced, available_vram_mb >= reduced)


def wait_for_gpu_fit(stage: str, read_free_mb: Callable[[], int | None], is_reduced_requested: bool = False,
                     observed: Mapping[str, ObservedPeak] | None = None,
                     wait_seconds: float | None = None, sleep: Callable[[float], None] = time.sleep,
                     now: Callable[[], float] = time.monotonic,
                     on_wait: Callable[[int, int], None] | None = None) -> tuple[GpuFit, int | None]:
    """Fits `stage` to the free VRAM, waiting up to `wait_seconds` for the memory another step of the app (or a program
    that is closing) holds to come back before giving up. Returns the fit and the last reading (None without GPU).
    `on_wait(free_mb, needed_mb)` is called once, when the wait starts."""
    deadline = now() + (FIT_WAIT_SECONDS if wait_seconds is None else wait_seconds)
    has_announced_wait = False
    while True:
        free = read_free_mb()
        if free is None:
            return GpuFit(is_reduced_requested, MEGA_BASE_PASS_SIZE, 0, True), None
        fit = fit_gpu_step(stage, free, is_reduced_requested, observed)
        if fit.fits or now() >= deadline:
            return fit, free
        if on_wait is not None and not has_announced_wait:
            has_announced_wait = True
            on_wait(free, fit.needed_mb)
        sleep(FIT_POLL_SECONDS)


def mega_pass_size_for_queue(machine: Machine, running: Iterable[RunningStep]) -> int:
    """Heads per pass with which the queue starts the Mega: the free VRAM minus what the running steps still have
    committed up to their peaks, so the Mega never takes what another step is going to occupy."""
    if machine.free_vram_mb is None:
        return MEGA_BASE_PASS_SIZE
    reserved_vram, _, _ = _reserved(running)
    return pick_mega_pass_size(machine.free_vram_mb - reserved_vram)


def running_mega_allowance(machine: Machine, others: Iterable[RunningStep], own_used_vram_mb: int | None,
                           observed: Mapping[str, ObservedPeak] | None = None) -> int | None:
    """The widest pass a running Mega may take now: the free VRAM read, plus what the Mega itself uses (its own
    sample: it is the Mega's to reuse), minus what the other running steps still have committed up to their peaks.
    None without a VRAM reading."""
    if machine.free_vram_mb is None:
        return None
    reserved_vram, _, _ = _reserved(others)
    return widest_mega_pass_size(machine.free_vram_mb + (own_used_vram_mb or 0) - reserved_vram, observed)


def _headroom_mb(peak_mb: int, used_mb: int | None, age_seconds: float) -> int:
    """What a running step may still take on top of what the reading already shows: its peak minus its sampled use; a
    step without a sample (or with a use of 0, which is no reading) keeps its whole peak during RAMP_SECONDS."""
    if used_mb:
        return max(0, peak_mb - used_mb)
    return peak_mb if age_seconds < RAMP_SECONDS else 0


def _reserved(running: Iterable[RunningStep]) -> tuple[int, int, int]:
    """VRAM, RAM and cores the steps in progress still have committed beyond the machine's readings: the rest of each
    one's expected peak, for its whole run."""
    vram = ram = cores = 0
    for step in running:
        cores += step.cost.cores
        vram += _headroom_mb(step.cost.vram_mb, step.used_vram_mb, step.age_seconds)
        ram += _headroom_mb(step.cost.ram_mb, step.used_ram_mb, step.age_seconds)
    return vram, ram, cores


def fits_free_memory(cost: StepCost, running: Iterable[RunningStep], machine: Machine) -> bool:
    """Whether the step's peak fits in what the machine has free now minus what the running steps still have
    committed, with the margins. Without a VRAM reading the VRAM is not checked (the engine checks it)."""
    vram, ram, _ = _reserved(running)
    if cost.vram_mb and machine.free_vram_mb is not None \
            and machine.free_vram_mb - vram < cost.vram_mb + VRAM_MARGIN_MB:
        return False
    return machine.free_ram_mb - ram >= cost.ram_mb + RAM_MARGIN_MB


def describe_free_memory() -> str:
    """The free VRAM (with the total) and the available RAM now, for logs: "VRAM 1200 of 8192 MB free, RAM 9000 MB
    available"."""
    vram = read_vram_mb() if device.has_gpu_driver() else None
    vram_text = "VRAM not readable" if vram is None else f"VRAM {vram[0]} of {vram[1]} MB free"
    return f"{vram_text}, RAM {read_available_ram_mb()} MB available"


def gpu_lock_file(environ: Mapping[str, str] | None = None) -> Path:
    """The GPU lock file: the one in ZAPADA_GPU_LOCK, otherwise gpu.lock in the cache folder."""
    environ = os.environ if environ is None else environ
    configured = environ.get(GPU_LOCK_VARIABLE)
    if configured:
        return Path(configured)
    return locations.resolve(locations.CACHE, environ) / GPU_LOCK_NAME


def has_disk_room(stage: str, running_stages: list[str]) -> bool:
    """Whether `stage` can start beside the running steps without exceeding MAX_DISK_HEAVY_JOBS disk-heavy ones."""
    if stage not in DISK_HEAVY_STAGES:
        return True
    return sum(1 for running in running_stages if running in DISK_HEAVY_STAGES) < MAX_DISK_HEAVY_JOBS


def has_gpu_turn(stage: str, running_gpu_stages: list[str]) -> bool:
    """Whether `stage` can start on the GPU beside the running GPU steps: one of ONE_AT_A_TIME_GPU_STAGES waits while
    another of them runs; every other step is free to start."""
    if stage not in ONE_AT_A_TIME_GPU_STAGES:
        return True
    return not any(running in ONE_AT_A_TIME_GPU_STAGES for running in running_gpu_stages)


def has_room(cost: StepCost, is_gpu_resource: bool, running: list[RunningStep], read_machine_now: Callable[[], Machine],
             setting: ParallelSetting, is_cpu_transcription_running: bool, is_waiting_for_memory: bool = False) -> bool:
    """Whether a step with that cost can start now. Manual: the fixed slots (1 CPU one while an AI transcription runs on
    CPU). Automatic: it fits in the free VRAM, the available RAM and the cores that remain; the first of its resource
    always starts, so the queue never gets stuck (the engine reports with its error if there is no memory). A step
    `is_waiting_for_memory` (it ran out of memory and waits to be retried) starts only when its peak fits in the free
    memory, in both modes and even if it would be the first of its resource."""
    if is_waiting_for_memory and not fits_free_memory(cost, running, read_machine_now()):
        return False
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
    if cost.vram_mb and machine.free_vram_mb is None:
        return False
    if not fits_free_memory(cost, running, machine):
        return False
    _, _, cores = _reserved(running)
    return cores + cost.cores <= machine.physical_cores
