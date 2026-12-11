"""Real VRAM and RAM peak of each AI step, observed on this machine and saved in the app's cache.

The `resource_budget.GPU_STEP_COSTS` table comes from measurements on another work and another machine load; what
the queue sees running here is more faithful. Per step the largest VRAM and RAM peak seen is saved (and the audio
duration with which the VRAM one was seen), and `resource_budget.step_cost` admits steps with the larger of the table
and what was observed. Format in docs/formats.md ("Costos observados"). It only uses the standard library and filelock
(the engines and the app read it).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from filelock import FileLock

from zapada.files import write_json_atomically
from zapada.runtime import locations

logger = logging.getLogger(__name__)

OBSERVED_COSTS_ENV = locations.LOCATIONS_BY_KEY[locations.OBSERVED_COSTS].variable
FORMAT_VERSION = 1


@dataclass(frozen=True)
class ObservedPeak:
    """The largest peak seen for a step: VRAM and RAM in MB, and the work's audio seconds with which the VRAM was
    seen."""

    vram_mb: int
    ram_mb: int
    audio_seconds: float
    samples: int


def observed_costs_path() -> Path:
    """The `observed_costs` location of zapada.runtime.locations."""
    return locations.observed_costs_file()


def read_observed_peaks(path: Path | None = None) -> dict[str, ObservedPeak]:
    """What was observed per step; empty if the file does not exist. An unreadable file is ignored and reported in the
    log (the next record rewrites it)."""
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
    """Adds an observation: the largest VRAM peak (with its duration) and the largest RAM peak are kept. Several
    sessions write at once: the file is read, merged and replaced under a lock."""
    path = path or observed_costs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(path.with_suffix(".lock")):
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
        write_json_atomically(path, payload)
