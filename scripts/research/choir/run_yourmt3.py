"""Ronda 11 D (investigación): transcribir pistas con YourMT3+ (YPTF.MoE+Multi, sin pitch shift).

Código de la Space oficial del autor (huggingface.co/spaces/mimbres/YourMT3, GPL-3.0) y pesos de
huggingface.co/mimbres/YourMT3 (Apache-2.0, sha256 ae38e415...). El checkpoint se lee con weights_only=True.

    cd <clon de la Space> && flock <gpu.lock> <venv>/bin/python run_yourmt3.py <salida> <audio>...

Escribe <salida>/<nombre>.mid y <salida>/<nombre>.yourmt3.json (notas con programa GM, tiempos de carga e inferencia).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import torch

sys.path.insert(0, str(Path.cwd() / "amt/src"))
sys.path.insert(0, str(Path.cwd()))

_original_load = torch.load


def load_weights_only(*arguments, **options):
    options["weights_only"] = True
    return _original_load(*arguments, **options)


torch.load = load_weights_only

import model_helper  # noqa: E402

ARGUMENTS = ["mc13_256_g4_all_v7_mt3f_sqr_rms_moe_wf4_n8k2_silu_rope_rp_b36_nops@last.ckpt", "-p", "2024",
             "-tk", "mc13_full_plus_256", "-dec", "multi-t5", "-nl", "26", "-enc", "perceiver-tf", "-sqr", "1",
             "-ff", "moe", "-wf", "4", "-nmoe", "8", "-kmoe", "2", "-act", "silu", "-epe", "rope", "-rp", "1",
             "-ac", "spec", "-hop", "300", "-atc", "1", "-pr", "16"]


def main(arguments: list[str]) -> int:
    output = Path(arguments[0])
    output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    model = model_helper.load_model_checkpoint(args=ARGUMENTS, device="cuda")
    load_seconds = time.monotonic() - started
    for audio in map(Path, arguments[1:]):
        started = time.monotonic()
        torch.cuda.reset_peak_memory_stats()
        with torch.autocast("cuda", dtype=torch.float16):
            midi = Path(model_helper.transcribe(model, {"filepath": str(audio), "track_name": audio.stem}))
        seconds = time.monotonic() - started
        target = output / f"{audio.stem}.mid"
        midi.replace(target)
        (output / f"{audio.stem}.yourmt3.json").write_text(json.dumps({
            "audio": str(audio), "load_seconds": round(load_seconds, 1), "seconds": round(seconds, 1),
            "peak_vram_mb": round(torch.cuda.max_memory_allocated() / 2**20)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
