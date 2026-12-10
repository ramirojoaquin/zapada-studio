"""Beat and downbeat tracking with Beat This (CPJKU) over audio.wav."""
from __future__ import annotations

import json
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import locations
from zapada.runtime.device import select_device
from zapada.transcription.notes_io import write_text_atomically

CHECKPOINT_NAME = "final0.ckpt"


def track_beats(audio_path: Path) -> tuple[list[float], list[float]]:
    """Beats and downbeats in seconds. Runs on the GPU if there is one and the app did not ask for CPU only
    (ZAPADA_DEVICE, see zapada.runtime.device); on CPU it uses the measured threads and lowers the process priority."""
    import torch
    from beat_this.inference import File2Beats

    checkpoint = locations.resolve(locations.TORCH_HOME) / "beat_this" / CHECKPOINT_NAME
    if not checkpoint.is_file():
        raise CodedError("beat-model-missing", path=str(checkpoint))
    tracker = File2Beats(checkpoint_path=str(checkpoint), device=select_device(torch), dbn=False)
    beats, downbeats = tracker(str(audio_path))
    return [float(value) for value in beats], [float(value) for value in downbeats]


def load_or_track_beats(audio_path: Path, cache_path: Path) -> tuple[list[float], list[float]]:
    """Reuses the cache if it is newer than the audio: the model takes minutes on a long piece."""
    if cache_path.is_file() and cache_path.stat().st_mtime >= audio_path.stat().st_mtime:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        return cached["beats"], cached["downbeats"]
    beats, downbeats = track_beats(audio_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomically(cache_path, json.dumps({"version": 1, "beats": beats, "downbeats": downbeats}))
    return beats, downbeats
