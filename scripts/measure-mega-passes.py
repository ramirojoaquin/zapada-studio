#!/usr/bin/env python3
"""Measures the VRAM peak of the Mega (separate-others) for each pass size: what decides how many heads fit per pass.

Usage: uv run python scripts/measure-mega-passes.py --audio other.flac --output mega-passes.jsonl --sizes 53,27,18,8
[--all-passes] [--chunk-seconds 10]
Each size runs in its own process (a fresh CUDA context, so the per-process nvidia-smi reading is that size's alone)
under the shared GPU lock (`--lock`, ZAPADA_GPU_LOCK by default; a flock that coexists with the flock command). For
each size it writes one JSON line: the memory the model holds once loaded (trunk and slots), torch's allocated and
reserved peaks over the pass, the per-process nvidia-smi peak (torch's pool plus the CUDA context), the CUDA context
alone, the peak RAM and the time. `--all-passes` runs every pass of the 53 heads at that size (as the engine does),
not one; `--chunk-seconds` changes the block length to see what the activations depend on (the app never changes it).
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

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
SAMPLE_SECONDS = 0.1


class ProcessVramSampler(threading.Thread):
    """Highest nvidia-smi reading of one process (torch's pool plus its CUDA context)."""

    def __init__(self, pid: int) -> None:
        super().__init__(daemon=True)
        self.pid = pid
        self.peak_mb = 0
        self.is_running = True

    def run(self) -> None:
        while self.is_running:
            self.peak_mb = max(self.peak_mb, resource_budget.read_gpu_memory_by_pid().get(self.pid, 0))
            time.sleep(SAMPLE_SECONDS)

    def stop(self) -> None:
        self.is_running = False
        self.join()


def measure_size(audio: Path, pass_size: int, is_all_passes: bool, chunk_seconds: float | None) -> dict:
    """Runs in the worker process: loads the model with `pass_size` slots and runs one pass (or all of them)."""
    import soundfile
    import torch
    sys.path.insert(0, str(ENGINE_DIR))
    from mega_model import MegaModel, read_head_names
    from mega_others import MEGA_CHECKPOINT_NAME, MEGA_CONFIG_NAME

    models = locations.resolve(locations.MODELS)
    checkpoint, config = models / MEGA_CHECKPOINT_NAME, models / MEGA_CONFIG_NAME
    torch.cuda.init()
    torch.zeros(1, device="cuda")
    context_mb = resource_budget.read_gpu_memory_by_pid().get(os.getpid(), 0)
    model = MegaModel(checkpoint, config, pass_size)
    if chunk_seconds is not None:
        model.inference["chunk_size"] = int(chunk_seconds * 44100)
    torch.cuda.synchronize()
    loaded_mb = torch.cuda.memory_allocated() / 2**20
    torch.cuda.reset_peak_memory_stats()
    signal, _ = soundfile.read(str(audio), dtype="float32", always_2d=True)
    names = read_head_names(config)
    batches = [names[start:start + pass_size] for start in range(0, len(names), pass_size)]
    if not is_all_passes:
        batches = batches[:1]
    started = time.perf_counter()
    for batch in batches:
        model.prune(batch)
        model.separate(signal.T)
        model.release_heads()
    torch.cuda.synchronize()
    seconds = time.perf_counter() - started
    model.close()
    return {"pass_size": pass_size, "passes": len(batches), "seconds": round(seconds, 2),
            "context_mb": context_mb, "loaded_allocated_mb": round(loaded_mb),
            "peak_allocated_mb": round(torch.cuda.max_memory_allocated() / 2**20),
            "peak_reserved_mb": round(torch.cuda.max_memory_reserved() / 2**20),
            "peak_ram_mb": resource_budget.read_peak_resident_mb()}


def run_worker(options: argparse.Namespace, pass_size: int) -> dict:
    """One size in its own process, with the nvidia-smi peak of that process."""
    command = [sys.executable, __file__, "--worker", str(pass_size), "--audio", str(options.audio)]
    if options.all_passes:
        command.append("--all-passes")
    if options.chunk_seconds is not None:
        command += ["--chunk-seconds", str(options.chunk_seconds)]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    sampler = ProcessVramSampler(process.pid)
    sampler.start()
    output, errors = process.communicate()
    sampler.stop()
    if process.returncode != 0:
        is_out_of_memory = "out of memory" in errors.lower()
        return {"pass_size": pass_size, "error": "out of memory" if is_out_of_memory else errors.strip()[-400:],
                "process_peak_mb": sampler.peak_mb}
    return {**json.loads(output.strip().splitlines()[-1]), "process_peak_mb": sampler.peak_mb}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sizes", default="53,27,18,14,11,9,8,7,6,5,4,3,2,1")
    parser.add_argument("--all-passes", action="store_true")
    parser.add_argument("--chunk-seconds", type=float)
    parser.add_argument("--lock", type=Path, default=resource_budget.gpu_lock_file())
    parser.add_argument("--worker", type=int, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.worker is not None:
        print(json.dumps(measure_size(options.audio, options.worker, options.all_passes, options.chunk_seconds)))
        return 0
    environment_note = os.environ.get("PYTORCH_CUDA_ALLOC_CONF", "")
    for pass_size in (int(value) for value in options.sizes.split(",")):
        with FileLock(options.lock):
            result = run_worker(options, pass_size)
        result.update(audio=options.audio.name, all_passes=options.all_passes, chunk_seconds=options.chunk_seconds,
                      allocator=environment_note)
        print(json.dumps(result), flush=True)
        if options.output is not None:
            with options.output.open("a", encoding="utf-8") as output:
                output.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
