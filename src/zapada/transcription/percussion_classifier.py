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

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from zapada.instruments.percussion_sounds import sound_classes
from zapada.runtime.model_downloads import ensure_model_files, load_models, models_directory

MODEL_ID = "zapada-percussion-classifier"
BATCH_PATCHES = 64


@dataclass(frozen=True)
class SoundJudgement:
    """What the classifier hears at each onset: the probability of each class (onsets x classes), whether percussion
    starts there (0 to 1) and the embedding (onsets x 128)."""

    probabilities: np.ndarray
    presence: np.ndarray
    embeddings: np.ndarray


@dataclass(frozen=True)
class SoundClassifier:
    """The classes with their thresholds and the layers: 3x3 convolutions (batch normalization folded in) with ReLU
    and a 2x2 max pooling between them, the maximum over time, a hidden layer and the output (a sigmoid per class plus
    the presence)."""

    classes: tuple[str, ...]
    thresholds: np.ndarray
    # Each convolution as a matrix (3 x 3 x input channels, output channels) and its bias.
    convolutions: tuple[tuple[np.ndarray, np.ndarray], ...]
    hidden: tuple[np.ndarray, np.ndarray]
    output: tuple[np.ndarray, np.ndarray]

    @classmethod
    def from_file(cls, path: Path) -> SoundClassifier:
        with np.load(path) as stored:
            classes = tuple(str(name) for name in stored["classes"])
            count = len([key for key in stored.files if key.startswith("conv") and key.endswith("_weight")])
            convolutions = tuple((convolution_matrix(stored[f"conv{index}_weight"]), stored[f"conv{index}_bias"])
                                 for index in range(count))
            classifier = cls(classes, stored["thresholds"].astype(np.float32), convolutions,
                             (stored["hidden_weight"], stored["hidden_bias"]),
                             (stored["output_weight"], stored["output_bias"]))
        unknown = sorted(set(classes) - set(sound_classes()))
        if unknown:
            raise ValueError(f"{path}: classes not in the sounds table: {unknown}")
        return classifier

    def judge(self, patches: np.ndarray) -> SoundJudgement:
        """The judgement of each patch (onsets x 2 x bands x frames)."""
        parts = [self.judge_batch(np.asarray(patches[start:start + BATCH_PATCHES], dtype=np.float32))
                 for start in range(0, len(patches), BATCH_PATCHES)]
        if not parts:
            hidden_size = self.hidden[1].size
            return SoundJudgement(np.zeros((0, len(self.classes)), np.float32), np.zeros(0, np.float32),
                                  np.zeros((0, hidden_size), np.float32))
        return SoundJudgement(*(np.concatenate([part[index] for part in parts]) for index in range(3)))

    def judge_batch(self, patches: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        values = np.ascontiguousarray(patches.transpose(0, 2, 3, 1))  # channels last: batch x bands x frames x 2
        for index, (matrix, bias) in enumerate(self.convolutions):
            values = np.maximum(convolve(values, matrix, bias), 0.0)
            if index < len(self.convolutions) - 1:
                values = max_pool(values)
        # The maximum over time, flattened channel by channel like the network it was trained as.
        features = values.max(axis=2).transpose(0, 2, 1).reshape(len(values), -1)
        embeddings = np.maximum(features @ self.hidden[0] + self.hidden[1], 0.0)
        logits = embeddings @ self.output[0] + self.output[1]
        probabilities = 1.0 / (1.0 + np.exp(-np.clip(logits, -60.0, 60.0)))
        return probabilities[:, :-1], probabilities[:, -1], embeddings

    def names(self, probabilities: np.ndarray) -> np.ndarray:
        """Which classes each onset is named (onsets x classes, booleans): those at or above their threshold."""
        return probabilities >= self.thresholds[None, :]


def convolution_matrix(weight: np.ndarray) -> np.ndarray:
    """A 3x3 convolution's weights (output x input channels x 3 x 3) as the matrix `convolve` multiplies by."""
    return np.ascontiguousarray(weight.transpose(2, 3, 1, 0).reshape(-1, len(weight)), dtype=np.float32)


def convolve(values: np.ndarray, matrix: np.ndarray, bias: np.ndarray) -> np.ndarray:
    """A 3x3 convolution with a 1-wide zero border, channels last (batch x height x width x channels): the 9 shifted
    copies side by side and one matrix product."""
    batch, height, width, _channels = values.shape
    padded = np.pad(values, ((0, 0), (1, 1), (1, 1), (0, 0)))
    columns = np.concatenate([padded[:, row:row + height, column:column + width, :]
                              for row in range(3) for column in range(3)], axis=3)
    result = columns.reshape(batch * height * width, -1) @ matrix + bias
    return result.reshape(batch, height, width, matrix.shape[1])


def max_pool(values: np.ndarray) -> np.ndarray:
    """2x2 max pooling, channels last (an odd last row or column is dropped, like torch)."""
    batch, height, width, channels = values.shape
    trimmed = values[:, :height // 2 * 2, :width // 2 * 2, :]
    return trimmed.reshape(batch, height // 2, 2, width // 2, 2, channels).max(axis=(2, 4))


@lru_cache(maxsize=1)
def load_classifier() -> SoundClassifier:
    """The classifier, its weights downloaded and verified the first time."""
    weights, = ensure_model_files(list(load_models()[MODEL_ID].files), models_directory())
    return SoundClassifier.from_file(weights)
