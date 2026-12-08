"""Seguimiento de pulsos y tiempos fuertes con Beat This (CPJKU) sobre audio.wav."""
from __future__ import annotations

import json
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import locations
from zapada.runtime.device import select_device

CHECKPOINT_NAME = "final0.ckpt"


def track_beats(audio_path: Path) -> tuple[list[float], list[float]]:
    """Pulsos y tiempos fuertes en segundos. Corre en la GPU si hay una y la app no pidió solo CPU
    (ZAPADA_DEVICE, ver zapada.runtime.device); en CPU usa los hilos medidos y baja la prioridad del proceso."""
    import torch
    from beat_this.inference import File2Beats

    checkpoint = locations.resolve(locations.TORCH_HOME) / "beat_this" / CHECKPOINT_NAME
    if not checkpoint.is_file():
        raise CodedError("beat-model-missing", path=str(checkpoint))
    tracker = File2Beats(checkpoint_path=str(checkpoint), device=select_device(torch), dbn=False)
    beats, downbeats = tracker(str(audio_path))
    return [float(value) for value in beats], [float(value) for value in downbeats]


def load_or_track_beats(audio_path: Path, cache_path: Path) -> tuple[list[float], list[float]]:
    """Reusa la caché si es más nueva que el audio: el modelo tarda minutos en una pieza larga."""
    if cache_path.is_file() and cache_path.stat().st_mtime >= audio_path.stat().st_mtime:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        return cached["beats"], cached["downbeats"]
    beats, downbeats = track_beats(audio_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({"version": 1, "beats": beats, "downbeats": downbeats}), encoding="utf-8")
    return beats, downbeats
