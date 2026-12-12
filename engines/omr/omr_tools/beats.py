"""Beat and downbeat tracking with Beat This (CPJKU) over audio.wav."""
from __future__ import annotations

from pathlib import Path

from zapada.runtime import locations
from zapada.runtime.device import select_device
from zapada.runtime.model_downloads import ensure_model_files, load_models
from zapada.score.beat_map import read_beats_file, write_beats_file

MODEL_ID = "beat-this-final0"


def track_beats(audio_path: Path) -> tuple[list[float], list[float]]:
    """Beats and downbeats in seconds. Runs on the GPU if there is one and the app did not ask for CPU only
    (ZAPADA_DEVICE, see zapada.runtime.device); on CPU it uses the measured threads and lowers the process priority."""
    import torch
    from beat_this.inference import File2Beats

    # The first time it downloads the checkpoint, verified by its sha256 (beat_this alone would fetch it unverified).
    model = load_models()[MODEL_ID]
    checkpoint, = ensure_model_files(list(model.files), locations.resolve(locations.TORCH_HOME) / "beat_this")
    tracker = File2Beats(checkpoint_path=str(checkpoint), device=select_device(torch), dbn=False)
    beats, downbeats = tracker(str(audio_path))
    return [float(value) for value in beats], [float(value) for value in downbeats]


def is_fresh(cache_path: Path, audio_path: Path) -> bool:
    return cache_path.is_file() and cache_path.stat().st_mtime >= audio_path.stat().st_mtime


def load_or_track_beats(audio_path: Path, beats_file: Path,
                        legacy_file: Path | None = None) -> tuple[list[float], list[float]]:
    """The beats of `analysis/beats.json` if it is newer than the audio (the model takes minutes on a long piece), else
    those of the cache an older score step left (`legacy_file`), else it tracks and writes `beats_file`."""
    for cache_path in (beats_file, legacy_file):
        if cache_path is not None and is_fresh(cache_path, audio_path):
            document = read_beats_file(cache_path)
            if document is not None:
                return document.beats, document.downbeats
    beats, downbeats = track_beats(audio_path)
    beats_file.parent.mkdir(parents=True, exist_ok=True)
    write_beats_file(beats_file, beats, downbeats)
    return beats, downbeats
