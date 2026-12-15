"""A stand-in for the percussion sound classifier in tests (the real weights are a downloaded model): it hears every
onset as percussion, names a class only where `name_onset` says so, and its embedding is the spectrum of what starts
at the onset (its level in the patch's first frames after the onset, as amplitude), so different synthetic sounds fall
in different groups."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

from zapada.instruments.percussion_sounds import sound_classes
from zapada.transcription.percussion_classifier import SoundJudgement
from zapada.transcription.percussion_hits import PATCH_BEFORE


def names_nothing(spectrum: np.ndarray) -> str | None:
    return None


class SpectrumClassifier:
    def __init__(self, name_onset: Callable[[np.ndarray], str | None] = names_nothing):
        self.classes = sound_classes()
        self.thresholds = np.full(len(self.classes), 0.5, dtype=np.float32)
        self.name_onset = name_onset

    def judge(self, patches: np.ndarray) -> SoundJudgement:
        spectra = 10 ** (4 * (patches[:, 0, :, PATCH_BEFORE:PATCH_BEFORE + 8].mean(axis=2) - 1))
        probabilities = np.zeros((len(patches), len(self.classes)), dtype=np.float32)
        for row, spectrum in enumerate(spectra):
            name = self.name_onset(spectrum)
            if name is not None:
                probabilities[row, self.classes.index(name)] = 1.0
        return SoundJudgement(probabilities, np.ones(len(patches), dtype=np.float32), spectra.astype(np.float32))

    def names(self, probabilities: np.ndarray) -> np.ndarray:
        return probabilities >= self.thresholds[None, :]
