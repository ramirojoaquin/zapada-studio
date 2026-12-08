#!/usr/bin/env python3
"""Mide el costo real de un paso del CLI zapada-studio: pico de VRAM, pico de RAM y tiempo.

Uso: scripts/measure_resources.py --label detect-mode --device auto|cpu --output medidas.jsonl -- detect-mode <obra>
Todo lo que sigue a `--` son los argumentos de zapada-studio. Un paso en GPU toma el candado compartido de la máquina
(filelock sobre el archivo de `--lock` o de ZAPADA_GPU_LOCK, que es un flock y convive con el comando flock) mientras corre y lo suelta al terminar. El pico de VRAM es el
del proceso y los que lanzó (nvidia-smi por pid, cada 0,2 s), sin lo que hagan los demás procesos de la placa (medir la
placa entera menos la base contaminaba la cifra con el escritorio y otras sesiones); la RAM es la residente más alta de la suma del
proceso y sus hijos (psutil, cada 0,2 s). Escribe una línea JSON por medición.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import subprocess
from pathlib import Path

from filelock import FileLock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from zapada import locations, resource_budget  # noqa: E402

CLI_PROGRAM = [sys.executable, "-m", "zapada"]
GPU_LOCK_VARIABLE = "ZAPADA_GPU_LOCK"
SAMPLE_SECONDS = 0.2


class VramSampler(threading.Thread):
    """Pico de VRAM y de RAM del árbol de procesos de `root_pid` (por pid, no de la placa entera)."""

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
    parser.add_argument("--env", action="append", default=[], metavar="CLAVE=VALOR")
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
