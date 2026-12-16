"""Beat and downbeat tracking with Beat This (CPJKU) over audio.wav: the model gives the frame activations and our bar
pointer decoder (zapada.score.beat_decoding) turns them into beats and bars of a consistent meter."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from zapada.runtime.device import is_gpu_device, progress_device, select_device
from zapada.runtime.model_downloads import BEAT_MODEL_ID, ensure_model_files, load_models, model_directory
from zapada.score.beat_decoding import decode_beats
from zapada.score.beat_map import read_beats_file, write_beats_file

MODEL_ID = BEAT_MODEL_ID


def load_frame_tracker(on_device: Callable[[str, bool], None] = lambda _device, _is_fallback: None) -> Any:
    """Beat This without its post-processing (`Audio2Frames`). Runs on the GPU if there is one and the app did not
    ask for CPU only (ZAPADA_DEVICE, see zapada.runtime.device); on CPU it uses the measured threads and lowers the
    process priority. `on_device` hears the processor it runs on (a value of `zapada.progress.DEVICES`) and whether
    that is a fallback from the graphics card."""
    import torch
    from beat_this.inference import Audio2Frames

    # The first time it downloads the checkpoint, verified by its sha256 (beat_this alone would fetch it unverified).
    model = load_models()[MODEL_ID]
    checkpoint, = ensure_model_files(list(model.files), model_directory(MODEL_ID))
    torch_device = select_device(torch)
    on_device(progress_device(torch_device), not is_gpu_device(torch_device))
    return Audio2Frames(checkpoint_path=str(checkpoint), device=torch_device)


def beat_activations(tracker: Any, audio_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """The beat and downbeat logits of each frame (50 per second) of an audio file."""
    from beat_this.preprocessing import load_audio

    signal, sample_rate = load_audio(str(audio_path))
    beat_logits, downbeat_logits = tracker(signal, sample_rate)
    return beat_logits.cpu().numpy(), downbeat_logits.cpu().numpy()


def track_beats(audio_path: Path, on_device: Callable[[str, bool], None] = lambda _device, _is_fallback: None,
                ) -> tuple[list[float], list[float]]:
    """Beats and downbeats in seconds: the activations of Beat This decoded with a bar pointer model."""
    beat_logits, downbeat_logits = beat_activations(load_frame_tracker(on_device), audio_path)
    decoded = decode_beats(beat_logits, downbeat_logits)
    return decoded.beats, decoded.downbeats


def is_fresh(cache_path: Path, audio_path: Path) -> bool:
    return cache_path.is_file() and cache_path.stat().st_mtime >= audio_path.stat().st_mtime


def load_or_track_beats(audio_path: Path, beats_file: Path) -> tuple[list[float], list[float]]:
    """The beats of `analysis/beats.json` if it is newer than the audio (the model takes minutes on a long piece), else
    it tracks and writes `beats_file`."""
    if is_fresh(beats_file, audio_path):
        document = read_beats_file(beats_file)
        if document is not None:
            return document.beats, document.downbeats
    beats, downbeats = track_beats(audio_path)
    beats_file.parent.mkdir(parents=True, exist_ok=True)
    write_beats_file(beats_file, beats, downbeats)
    return beats, downbeats
