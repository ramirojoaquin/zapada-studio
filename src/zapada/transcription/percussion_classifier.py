"""The sound classifier of the percussion transcription: a small convolutional network, run in numpy, that hears the
patch of an onset (`percussion_hits.onset_patches`) and says which classes of `percussion_sounds.toml` start there
(several at once), whether any percussion starts there, and a 128-number summary of the sound (its embedding, to
group the sounds it cannot name).

Trained by `scripts/train-percussion-classifier.py` on labeled clips made from one-shots of CC0, CC-BY, MIT and
GPL-2.0-or-later sound sources (docs/licenses.md, "Percussion classifier"); its weights are the
`zapada-percussion-classifier` model of the manifest (own work, GPL-3.0-or-later), downloaded on first use. Each class
names a hit only from its own threshold up, the one that reached 93 % precision on the validation clips.
"""
from __future__ import annotations

from functools import lru_cache

from zapada.audio.sound_network import SoundClassifier
from zapada.instruments.percussion_sounds import sound_classes
from zapada.runtime.model_downloads import ensure_model_files, load_models, models_directory

MODEL_ID = "zapada-percussion-classifier"


@lru_cache(maxsize=1)
def load_classifier() -> SoundClassifier:
    """The classifier, its weights downloaded and verified the first time."""
    weights, = ensure_model_files(list(load_models()[MODEL_ID].files), models_directory())
    return SoundClassifier.from_file(weights, sound_classes())
