"""Quality and resource options the person chooses in Settings and the engines read from the environment.

The app writes them into the environment of every engine process (`JobQueue._start`, next to ZAPADA_DEVICE) and the
engines read them here, with the standard library only so every environment can import it.

- ZAPADA_SEPARATION_QUALITY: `fast`, `balanced` or `maximum`. It sets the overlap passes of the separation models.
  `maximum` keeps what each model has always used (its own overlap; 4 for the karaoke) and is what an engine does when
  the variable is missing or invalid. `balanced` uses at most 2 passes and `fast` 1 (each pass is one more run of the
  model over every part of the audio, so the time is about proportional to the passes).
- ZAPADA_MEMORY_PROFILE: `auto` (the default) or `reduced`. `reduced` asks every GPU step for its memory-saving way of
  running (half precision for the Roformers, batches of 1 for the lyrics,
  see `zapada.runtime.resource_budget.REDUCED_GPU_STEP_VRAM_MB`). With `auto` an engine uses the normal way and drops
  to the reduced one only when the free VRAM does not fit the normal one. The fast separation quality asks for it too.
- ZAPADA_CPU_THREADS: the most CPU threads an engine may use, a whole number from 1; missing or invalid means no limit
  (the engines pick the threads measured for the machine, `zapada.runtime.device.cpu_thread_count`).
"""
from __future__ import annotations

import os
from collections.abc import Mapping

QUALITY_ENV = "ZAPADA_SEPARATION_QUALITY"
CPU_THREADS_ENV = "ZAPADA_CPU_THREADS"
MEMORY_PROFILE_ENV = "ZAPADA_MEMORY_PROFILE"
AUTO = "auto"
REDUCED = "reduced"
MEMORY_PROFILE_CHOICES = (AUTO, REDUCED)
FAST = "fast"
BALANCED = "balanced"
MAXIMUM = "maximum"
QUALITY_CHOICES = (FAST, BALANCED, MAXIMUM)
FAST_PASSES = 1
BALANCED_PASSES = 2


# A card with less VRAM than this (a 6 GB card reports 6144 MB, an 8 GB one 8192) starts on the fast quality: the
# maximum one asks for more memory than such a card has next to the desktop.
SMALL_GPU_VRAM_MB = 7000


def default_quality(is_on_cpu: bool, total_vram_mb: int | None = None) -> str:
    """What is chosen before the person chooses: the best quality with a GPU that has room (`total_vram_mb`, None if
    unknown) and the fast one without a GPU or on a small card."""
    if is_on_cpu or (total_vram_mb is not None and total_vram_mb < SMALL_GPU_VRAM_MB):
        return FAST
    return MAXIMUM


def read_quality(environ: Mapping[str, str] | None = None) -> str:
    """One of QUALITY_CHOICES; a missing or invalid value counts as `maximum` (the behavior before this option)."""
    value = (os.environ if environ is None else environ).get(QUALITY_ENV, MAXIMUM)
    return value if value in QUALITY_CHOICES else MAXIMUM


def limit_passes(model_passes: int | None, environ: Mapping[str, str] | None = None) -> int | None:
    """The overlap passes to run given the model's own (None: the model's default is left to the separator). With
    `maximum` they are the model's; `balanced` caps them at 2 (also when the model's default is not known here) and
    `fast` at 1."""
    quality = read_quality(environ)
    if quality == FAST:
        return FAST_PASSES
    if quality == BALANCED:
        return BALANCED_PASSES if model_passes is None else min(model_passes, BALANCED_PASSES)
    return model_passes


def read_memory_profile(environ: Mapping[str, str] | None = None) -> str:
    """`reduced` or `auto`; a missing or invalid value counts as `auto`."""
    value = (os.environ if environ is None else environ).get(MEMORY_PROFILE_ENV, AUTO)
    return value if value in MEMORY_PROFILE_CHOICES else AUTO


def wants_reduced_memory(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the engine must run in its memory-saving way from the start: the app asked for it (the retry after a
    GPU out-of-memory error) or the separation quality is fast, which is the light mode of the app."""
    return read_memory_profile(environ) == REDUCED or read_quality(environ) == FAST


def read_thread_limit(environ: Mapping[str, str] | None = None) -> int | None:
    """The CPU threads an engine may use, or None for no limit (unset, not a whole number or below 1)."""
    try:
        limit = int((os.environ if environ is None else environ).get(CPU_THREADS_ENV, ""))
    except ValueError:
        return None
    return limit if limit >= 1 else None


def build_environment(quality: str, thread_limit: int | None) -> dict[str, str]:
    """The variables the app puts in an engine process for the chosen options (no thread limit: none)."""
    environment = {QUALITY_ENV: quality}
    if thread_limit is not None:
        environment[CPU_THREADS_ENV] = str(thread_limit)
    return environment
