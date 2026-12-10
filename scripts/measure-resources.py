#!/usr/bin/env python3
"""Measures the real cost of a zapada-studio CLI step: peak VRAM, peak RAM and time.

Usage: uv run python scripts/measure-resources.py --label detect-mode --device auto|cpu --output measurements.jsonl -- detect-mode <work>
Everything after `--` is the zapada-studio arguments. A GPU step takes the machine-wide shared lock (a filelock on the
file of `--lock` or ZAPADA_GPU_LOCK, which is a flock and coexists with the flock command) while it runs and releases it
when done. The VRAM peak is that of the process and those it launched (nvidia-smi per pid, every 0.2 s), without what
the other processes on the card do (measuring the whole card minus the baseline polluted the figure with the desktop
and other programs); the RAM is the highest resident size of the sum of the process and its children (psutil, every
0.2 s). Writes one JSON line per measurement.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from filelock import FileLock

from zapada.runtime import locations, resource_budget

CLI_PROGRAM = [sys.executable, "-m", "zapada"]
GPU_LOCK_VARIABLE = "ZAPADA_GPU_LOCK"
SAMPLE_SECONDS = 0.2


class VramSampler(threading.Thread):
    """Peak VRAM and RAM of the process tree of `root_pid` (per pid, not the whole card)."""

    def __init__(self, root_pid: int) -> None:
        super().__init__(daemon=True)
        self.root_pid = root_pid
        self.peak_mb = 0
        self.peak_ram_mb = 0
        self.is_running = True

    def run(self) -> None:
        while self.is_running:
            vram_mb, ram_mb = resource_budget.read_step_usage(self.root_pid)
            self.peak_mb = max(self.peak_mb, vram_mb)
            self.peak_ram_mb = max(self.peak_ram_mb, ram_mb)
            time.sleep(SAMPLE_SECONDS)

    def stop(self) -> None:
        self.is_running = False
        self.join()


def measure(arguments: list[str], environment: dict[str, str], log_path: Path) -> dict:
    started = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([*CLI_PROGRAM, *arguments], stdout=log, stderr=subprocess.STDOUT, env=environment)
        sampler = VramSampler(process.pid)
        sampler.start()
        exit_code = process.wait()
    seconds = time.perf_counter() - started
    sampler.stop()
    return {"exit_code": exit_code, "seconds": round(seconds, 1),
            "peak_vram_mb": sampler.peak_mb, "peak_ram_mb": sampler.peak_ram_mb}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--device", choices=("auto", "cpu"), default="auto")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lock", type=Path,
                        default=Path(os.environ.get(GPU_LOCK_VARIABLE) or locations.resolve(locations.CACHE) / "gpu.lock"))
    parser.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--audio-seconds", type=float, default=60.0)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    arguments = [value for value in options.arguments if value != "--"]
    environment = dict(os.environ, ZAPADA_DEVICE=options.device)
    environment.update(pair.split("=", 1) for pair in options.env)
    log_path = options.output.with_name(f"{options.label}.log")
    options.lock.parent.mkdir(parents=True, exist_ok=True)
    if options.device == "auto":
        with FileLock(options.lock):
            result = measure(arguments, environment, log_path)
    else:
        result = measure(arguments, environment, log_path)
    result.update(label=options.label, device=options.device, env=options.env, arguments=arguments,
                  seconds_per_audio_minute=round(result["seconds"] / options.audio_seconds * 60, 1))
    with options.output.open("a", encoding="utf-8") as output:
        output.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
