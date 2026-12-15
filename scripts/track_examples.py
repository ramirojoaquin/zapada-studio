"""Labeled windows for the track instrument classifier, made from the phrase banks of scripts/track_sources.py, for
scripts/train-track-classifier.py.

A training example is what a separated track sounds like: a phrase of one instrument (the target), other phrases
leaking into it 8 to 35 dB lower (any instrument, a voice or drums, a third of the time one of the target's own
family), and, most of the time, what a separation leaves of that mix (`separation_artifacts`: a soft spectral mask
from the target's and the leakage's magnitudes, smoothed, with a floor, and sometimes holes); then the percussion
classifier's random equalization, filters, compression, reverb, noise and level (scripts/percussion_patterns.py,
`augment`). Phrases of the separated banks (real outputs of the app's separation, see
scripts/evaluate-track-classifier.py `harvest`) are used as they are, with that last augmentation only.

Each example gives EXAMPLE_WINDOWS windows of audio (or of the classifier's front end,
`track_classifier.track_patches`), its classes (`track_classifier.targets_of`: the instrument and its families) and
its presence (1 when the target is an instrument or family the classifier names, 0 for a voice, drums or an
instrument it has no class for).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy import ndimage, signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from percussion_patterns import augment, shifted
from percussion_sources import Bank
from track_sources import NOT_NAMED

from zapada.separation.curation import TAXONOMY, ancestors
from zapada.separation.track_classifier import CLASSES, SAMPLE_RATE, WINDOW_SAMPLES, targets_of, track_patches

EXAMPLE_WINDOWS = 2
NEGATIVE_SHARE = 0.2
SEPARATED_SHARE = 0.3
ARTIFACT_SHARE = 0.7
# Family labels (ensembles) are picked half as often as an instrument.
FAMILY_LABEL_WEIGHT = 0.5
LEAK_COUNTS = (0, 1, 2, 3)
LEAK_COUNT_WEIGHTS = (0.15, 0.35, 0.33, 0.17)
SAME_FAMILY_LEAK_SHARE = 0.33


class PhraseLibrary:
    """The phrases of some banks by label and, inside a label, by source; and those of the separated banks apart."""

    def __init__(self, banks: list[Bank], separated: list[Bank] | None = None):
        self.by_label: dict[str, dict[str, list[np.ndarray]]] = {}
        for bank in banks:
            for clip, label in zip(bank.clips, bank.labels, strict=True):
                self.by_label.setdefault(label, {}).setdefault(bank.source, []).append(clip)
        self.separated: dict[str, list[np.ndarray]] = {}
        for bank in separated or []:
            for clip, label in zip(bank.clips, bank.labels, strict=True):
                self.separated.setdefault(label, []).append(clip)
        self.named = sorted(label for label in self.by_label if label != NOT_NAMED)
        weights = np.array([FAMILY_LABEL_WEIGHT if TAXONOMY[label].is_family else 1.0 for label in self.named])
        self.weights = weights / weights.sum()
        self.separated_labels = sorted(self.separated)

    def pick(self, label: str, rng: np.random.Generator, source: str | None = None) -> tuple[str, np.ndarray]:
        """A phrase of `label` from `source` (or from a source chosen at random, each source of the label equally
        likely, so a small recorded library weighs as much as a big soundfont)."""
        sources = self.by_label[label]
        name = source if source in sources else sorted(sources)[int(rng.integers(len(sources)))]
        phrases = sources[name]
        return name, phrases[int(rng.integers(len(phrases)))].astype(np.float32)

    def family_of(self, label: str) -> list[str]:
        """The labels that share a family with `label` (a trumpet's: the brass and the woodwinds)."""
        families = set(ancestors(label)) | ({label} if TAXONOMY[label].is_family else set())
        return [other for other in self.named if other != label
                and families & (set(ancestors(other)) | {other})]


def fitted(phrase: np.ndarray, length: int, rng: np.random.Generator) -> np.ndarray:
    """`length` samples of a phrase from a random place (padded with silence if it is shorter)."""
    if phrase.size <= length:
        return np.pad(phrase, (0, length - phrase.size))
    start = int(rng.integers(0, phrase.size - length + 1))
    return phrase[start:start + length]


def rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)) + 1e-9)


def separation_artifacts(target: np.ndarray, leakage: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """What a separator leaves of target + leakage: a soft mask |T|^p / (|T|^p + a |I|^p) smoothed over time and
    frequency, with a floor that lets some of everything through, sometimes holes where the target was weak."""
    _, _, target_stft = signal.stft(target, nperseg=1024, noverlap=768)
    _, _, leak_stft = signal.stft(leakage, nperseg=1024, noverlap=768)
    power = rng.uniform(1.0, 2.0)
    target_power, leak_power = np.abs(target_stft) ** power, np.abs(leak_stft) ** power
    mask = target_power / (target_power + rng.uniform(0.3, 4.0) * leak_power + 1e-12)
    size = (int(rng.integers(1, 6)), int(rng.integers(1, 6)))
    mask = ndimage.uniform_filter(mask, size=size)
    floor = rng.uniform(0.0, 0.15)
    mask = floor + (1 - floor) * mask
    if rng.random() < 0.25:
        weak = np.abs(target_stft) < np.percentile(np.abs(target_stft), rng.uniform(30, 70))
        mask = np.where(weak, mask * rng.uniform(0.0, 0.3), mask)
    _, audio = signal.istft(mask * (target_stft + leak_stft), nperseg=1024, noverlap=768)
    return audio[:target.size].astype(np.float32)


def make_example(library: PhraseLibrary, rng: np.random.Generator, label: str | None = None,
                 source: str | None = None) -> tuple[np.ndarray, str]:
    """EXAMPLE_WINDOWS windows of audio, one after the other, and their label (see the module's docstring); with
    `label` (and `source`), one of that label (from that source)."""
    length = WINDOW_SAMPLES * EXAMPLE_WINDOWS
    if label is None and library.separated_labels and rng.random() < SEPARATED_SHARE:
        label = library.separated_labels[int(rng.integers(len(library.separated_labels)))]
        phrases = library.separated[label]
        audio = fitted(phrases[int(rng.integers(len(phrases)))].astype(np.float32), length, rng)
        return augment(audio, rng, SAMPLE_RATE), label
    if label is None and rng.random() < NEGATIVE_SHARE and NOT_NAMED in library.by_label:
        label = NOT_NAMED
    elif label is None:
        label = library.named[int(rng.choice(len(library.named), p=library.weights))]
    _source, phrase = library.pick(label, rng, source)
    if rng.random() < 0.3:
        phrase = shifted(phrase, rng.uniform(-1, 1))
    target = fitted(phrase, length, rng)
    target = target / rms(target) * 0.1
    leakage = np.zeros(length, np.float32)
    family = library.family_of(label) if label != NOT_NAMED else []
    for _ in range(int(rng.choice(LEAK_COUNTS, p=LEAK_COUNT_WEIGHTS))):
        if family and rng.random() < SAME_FAMILY_LEAK_SHARE:
            other = family[int(rng.integers(len(family)))]
        else:
            labels = [*library.named, NOT_NAMED] if NOT_NAMED in library.by_label else library.named
            other = labels[int(rng.integers(len(labels)))]
        _, leak = library.pick(other, rng)
        leak = fitted(leak, length, rng)
        leakage += leak / rms(leak) * 0.1 * 10 ** (rng.uniform(-35, -8) / 20)
    audio = separation_artifacts(target, leakage, rng) if rng.random() < ARTIFACT_SHARE else target + leakage
    return augment(audio, rng, SAMPLE_RATE), label


def label_targets(label: str) -> np.ndarray:
    """The classes of a label (0 or 1 for each of CLASSES)."""
    targets = np.zeros(len(CLASSES), dtype=np.uint8)
    if label != NOT_NAMED:
        for name in targets_of(label):
            targets[CLASSES.index(name)] = 1
    return targets


def example_windows(audio: np.ndarray, label: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The example's windows of audio (float16; the training turns them into patches on the GPU), their classes and
    their presence."""
    windows = audio[:WINDOW_SAMPLES * EXAMPLE_WINDOWS].reshape(EXAMPLE_WINDOWS, WINDOW_SAMPLES)
    targets = np.repeat(label_targets(label)[None, :], len(windows), axis=0)
    present = np.full(len(windows), 0 if label == NOT_NAMED else 1, dtype=np.uint8)
    return windows.astype(np.float16), targets, present


def example_rows(audio: np.ndarray, label: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The patches of the example's windows (`track_classifier.track_patches`), their classes and their presence."""
    windows, targets, present = example_windows(audio, label)
    return track_patches(windows.astype(np.float32)), targets, present
