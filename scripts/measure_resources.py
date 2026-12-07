#!/usr/bin/env python3
"""Mide el costo real de un paso de run.sh: pico de VRAM, pico de RAM y tiempo.

Uso: scripts/measure_resources.py --label detect-mode --device auto|cpu --output medidas.jsonl -- detect-mode <obra>
Todo lo que sigue a `--` son los argumentos de run.sh. Un paso en GPU toma el candado compartido de la máquina
(flock sobre <ruta local>) mientras corre y lo suelta al terminar. El pico de VRAM es el
del proceso y los que lanzó (nvidia-smi por pid, cada 0,2 s), sin lo que hagan los demás procesos de la placa (medir la
placa entera menos la base contaminaba la cifra con el escritorio y otras sesiones); la RAM es el VmHWM más alto entre
el proceso y sus hijos (wait4). Escribe una línea JSON por medición.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import threading
import time
from pathlib import Path
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from zapada import resource_budget  # noqa: E402

RUN_SCRIPT = Path(__file__).resolve().parents[1] / "run.sh"
DEFAULT_LOCK = Path("<ruta local>")
SAMPLE_SECONDS = 0.2


class VramSampler(threading.Thread):
    """Pico de VRAM del árbol de procesos de `root_pid` (por pid, no de la placa entera)."""

    def __init__(self, root_pid: int) -> None:
        super().__init__(daemon=True)
        self.root_pid = root_pid
        self.peak_mb = 0
        self.is_running = True

    def run(self) -> None:
        while self.is_running:
            vram_mb, _ = resource_budget.read_step_usage(self.root_pid)
            self.peak_mb = max(self.peak_mb, vram_mb)
            time.sleep(SAMPLE_SECONDS)

    def stop(self) -> None:
        self.is_running = False
        self.join()


def measure(arguments: list[str], environment: dict[str, str], log_path: Path) -> dict:
    started = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(RUN_SCRIPT), *arguments], stdout=log, stderr=subprocess.STDOUT, env=environment)
        sampler = VramSampler(process.pid)
        sampler.start()
        _, status, usage = os.wait4(process.pid, 0)
    seconds = time.perf_counter() - started
    sampler.stop()
    return {"exit_code": os.waitstatus_to_exitcode(status), "seconds": round(seconds, 1),
            "peak_vram_mb": sampler.peak_mb, "peak_ram_mb": usage.ru_maxrss // 1024}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--device", choices=("auto", "cpu"), default="auto")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    parser.add_argument("--env", action="append", default=[], metavar="CLAVE=VALOR")
    parser.add_argument("--audio-seconds", type=float, default=60.0)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    arguments = [value for value in options.arguments if value != "--"]
    environment = dict(os.environ, ZAPADA_DEVICE=options.device)
    environment.update(pair.split("=", 1) for pair in options.env)
    log_path = options.output.with_name(f"{options.label}.log")
    options.lock.parent.mkdir(parents=True, exist_ok=True)
    with options.lock.open("w") as lock:
        if options.device == "auto":
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            result = measure(arguments, environment, log_path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    result.update(label=options.label, device=options.device, env=options.env, arguments=arguments,
                  seconds_per_audio_minute=round(result["seconds"] / options.audio_seconds * 60, 1))
    with options.output.open("a", encoding="utf-8") as output:
        output.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
