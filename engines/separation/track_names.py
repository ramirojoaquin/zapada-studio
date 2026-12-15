"""EfficientAT (mn10_as, the one `curate-stems` already loads for the drums) over the family tracks of the Mega: the
score of each instrument label per track, from which zapada.separation.track_naming suggests a name. CPU, a fraction
of a second per track after loading the model once.
"""
from __future__ import annotations

from pathlib import Path

import drums_kind

from zapada.separation import track_naming


def score_tracks(audios: dict[str, Path], checkpoint: Path) -> dict[str, dict]:
    """For each key, `{"scores": {label: share}, "windows": n}` of its file; a track with no window that sounds has
    no scores. The model is loaded once for all of them."""
    import librosa

    if not audios:
        return {}
    model, mel = drums_kind.load_classifier(checkpoint)
    scored = {}
    for key, audio in audios.items():
        signal, _ = librosa.load(str(audio), sr=track_naming.SAMPLE_RATE, mono=True,
                                 duration=track_naming.MAX_SECONDS)
        windows = track_naming.select_windows(signal)
        if not len(windows):
            scored[key] = {"scores": {}, "windows": 0}
            continue
        probabilities = drums_kind.classify_windows(model, mel, windows)
        scored[key] = {"scores": track_naming.label_scores(probabilities), "windows": len(windows)}
    return scored
