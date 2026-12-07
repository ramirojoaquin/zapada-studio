"""Pico real de VRAM y de RAM de cada paso de IA, observado en esta máquina y guardado en la caché de la app.

La tabla de `resource_budget.GPU_STEP_COSTS` sale de mediciones en otra obra y otra carga de la máquina; lo que la cola
ve correr acá es más fiel. Por paso se guarda el mayor pico visto de VRAM y de RAM (y la duración del audio con la que
se vio el de VRAM), y `resource_budget.step_cost` admite pasos con el mayor entre la tabla y lo observado. Formato en
docs/formats.md ("Costos observados"). Solo usa la biblioteca estándar (la leen los motores y la app).
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

OBSERVED_COSTS_ENV = "ZAPADA_OBSERVED_COSTS"
FILE_NAME = "observed-costs.json"
FORMAT_VERSION = 1


@dataclass(frozen=True)
class ObservedPeak:
    """El mayor pico visto de un paso: VRAM y RAM en MB, y los segundos de audio de la obra con la que se vio la VRAM."""

    vram_mb: int
    ram_mb: int
    audio_seconds: float
    samples: int


def observed_costs_path() -> Path:
    """`ZAPADA_OBSERVED_COSTS` si está, o `<caché XDG>/zapada/observed-costs.json`."""
    override = os.environ.get(OBSERVED_COSTS_ENV)
    if override:
        return Path(override)
    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache_home) / "zapada" / FILE_NAME


def read_observed_peaks(path: Path | None = None) -> dict[str, ObservedPeak]:
    """Lo observado por paso; vacío si el archivo no existe. Un archivo ilegible se ignora y se avisa en el log
    (el siguiente registro lo reescribe)."""
    path = path or observed_costs_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return {stage: ObservedPeak(int(entry["vram_mb"]), int(entry["ram_mb"]), float(entry["audio_seconds"]),
                                    int(entry["samples"]))
                for stage, entry in payload["steps"].items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as error:
        logger.warning("Costos observados ilegibles en %s: %s", path, error)
        return {}


def record_observed_peak(stage: str, vram_mb: int, ram_mb: int, audio_seconds: float,
                         path: Path | None = None) -> None:
    """Suma una observación: se queda el mayor pico de VRAM (con su duración) y el mayor de RAM. Varias sesiones
    escriben a la vez: el archivo se lee, se combina y se reemplaza bajo un candado."""
    path = path or observed_costs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        peaks = read_observed_peaks(path)
        previous = peaks.get(stage)
        if previous is None:
            merged = ObservedPeak(vram_mb, ram_mb, audio_seconds, 1)
        else:
            is_vram_higher = vram_mb > previous.vram_mb
            merged = ObservedPeak(max(vram_mb, previous.vram_mb), max(ram_mb, previous.ram_mb),
                                  audio_seconds if is_vram_higher else previous.audio_seconds, previous.samples + 1)
        peaks[stage] = merged
        payload = {"version": FORMAT_VERSION,
                   "steps": {name: {"vram_mb": peak.vram_mb, "ram_mb": peak.ram_mb,
                                    "audio_seconds": round(peak.audio_seconds, 1), "samples": peak.samples}
                             for name, peak in sorted(peaks.items())}}
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2)
        os.replace(temporary, path)
