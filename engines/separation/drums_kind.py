"""EfficientAT (mn10_as, AudioSet, MIT) over the drums track of BS-Roformer-SW: the mean probability of the classes
the drum kit or percussion rule reads (zapada.separation.stem_curation.classify_drums). It runs on the CPU: the model
is small (19.7 MB) and a song takes a few seconds.

The model code is vendored and reduced in vendor_efficientat/ (MIT, see its README); the checkpoint is downloaded and
verified like the separation models (zapada/runtime/separation_models.json).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from zapada.runtime.device import limit_threads
from zapada.runtime.model_downloads import load_models
from zapada.runtime.resource_budget import CORES_PER_CPU_JOB
from zapada.separation.stem_curation import DRUMS_CLASSES

EFFICIENTAT_MODEL_ID = "efficientat-mn10-as"
EFFICIENTAT_CHECKPOINT_NAME = load_models()[EFFICIENTAT_MODEL_ID].weights.name
SAMPLE_RATE = 32000
WINDOW_SECONDS = 10
# Index of each class in the 527 outputs (metadata/class_labels_indices.csv of EfficientAT, the AudioSet ontology).
CLASS_INDICES = {"Drum kit": 162, "Snare drum": 165, "Bass drum": 168, "Timpani": 169, "Cymbal": 171, "Hi-hat": 172,
                 "Silence": 500}


def window_starts(sample_count: int, window: int) -> list[int]:
    """Start of each window of `window` samples; a last window shorter than half is left out (as in the validation)."""
    return [start for start in range(0, max(sample_count - window // 2, 1), window)
            if sample_count - start >= window // 2]


def score_drums(audio: Path, checkpoint: Path) -> dict:
    """The mean probability of each class of DRUMS_CLASSES over 10 s windows of the track, and how many windows."""
    import librosa
    import torch
    from vendor_efficientat.mn import get_model
    from vendor_efficientat.preprocess import AugmentMelSTFT

    # curate-stems is a CPU step of the queue, which books CORES_PER_CPU_JOB cores for it (a few seconds).
    torch.set_num_threads(limit_threads(CORES_PER_CPU_JOB))
    model = get_model()
    model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
    model.eval()
    mel = AugmentMelSTFT()
    mel.eval()
    signal, _ = librosa.load(str(audio), sr=SAMPLE_RATE, mono=True)
    window = SAMPLE_RATE * WINDOW_SECONDS
    probabilities = []
    with torch.no_grad():
        for start in window_starts(len(signal), window):
            segment = torch.from_numpy(np.ascontiguousarray(signal[start:start + window]))[None]
            logits = model(mel(segment).unsqueeze(0))
            probabilities.append(torch.sigmoid(logits.float()).squeeze(0).numpy())
    if not probabilities:
        return {"scores": {name: 0.0 for name in DRUMS_CLASSES}, "windows": 0}
    mean = np.mean(probabilities, axis=0)
    return {"scores": {name: round(float(mean[CLASS_INDICES[name]]), 4) for name in DRUMS_CLASSES},
            "windows": len(probabilities)}
