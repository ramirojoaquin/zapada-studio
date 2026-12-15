"""Our instrument classifier of the separated tracks: what instrument a track of the separation is, named at the depth
it is sure of (the instrument, or only its family when the exact one is unsure).

A small convolutional network (`zapada.audio.sound_network`, the one the percussion classifier also uses) hears
windows of about 3 s of the track (`track_patches`) and gives, per window, the probability of each class (an
instrument or a family of the taxonomy, several at once: a saxophone is also a woodwind and a wind) and whether an
instrument it names sounds there at all (the presence). The track's scores are the windows' probabilities averaged
with their presence as weight (`judge_track`), and `name_track` takes the instrument whose score reaches its own
threshold, or else the narrowest family that reaches its own. The thresholds are stored with the weights: the ones
that reached TARGET_PRECISION on the validation tracks of the training (scripts/train-track-classifier.py).

Trained only on sounds whose licenses allow GPL-3.0-or-later weights (docs/licenses.md, "Track instrument
classifier"); the weights are the `zapada-track-classifier` model of the manifest, downloaded the first time a
separation needs them. Without Qt or torch: numpy and librosa.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from zapada.audio.sound_network import SoundClassifier
from zapada.runtime.model_downloads import ensure_model_files, load_models, models_directory
from zapada.separation.curation import ancestors

MODEL_ID = "zapada-track-classifier"

# The instruments it names, each a head of the taxonomy.
INSTRUMENTS = ("piano", "digital-piano", "organ", "harpsichord", "synth", "accordion", "harmonica",
               "acoustic-guitar", "electric-guitar", "bass", "harp", "violin", "viola", "cello", "double-bass",
               "flute", "clarinet", "oboe", "bassoon", "saxophone", "trumpet", "trombone", "french-horn", "tuba")
# The families it names when the instrument is unsure (each a family head of the taxonomy), the narrowest first: a
# track is named "wind" (Winds) only when neither woodwinds nor brass reaches its threshold.
FAMILIES = ("keys", "guitar", "bowed_strings", "woodwind", "brass", "wind")
CLASSES = (*INSTRUMENTS, *FAMILIES)

# The front end: mono at 22,050 Hz, a mel spectrum of 96 bands from 30 Hz to 11,025 Hz every 512 samples (23 ms), and
# windows of 128 frames (2.97 s).
SAMPLE_RATE = 22050
FFT_SIZE = 1024
HOP_LENGTH = 512
MEL_BANDS = 96
MEL_LOW_HZ = 30.0
MEL_HIGH_HZ = 11025.0
PATCH_FRAMES = 128
WINDOW_SAMPLES = PATCH_FRAMES * HOP_LENGTH
# The level channel spans 80 dB under the window's loudest bin; the rise channel, 20 dB of growth from a frame to the
# next.
LEVEL_RANGE_DB = 80.0
RISE_RANGE_DB = 20.0

# The windows heard of a track: those within 25 dB of its loudest window and above -60 dBFS, evenly picked up to 24.
ACTIVE_WINDOW_RANGE_DB = 25.0
SILENT_WINDOW_DBFS = -60.0
MAX_WINDOWS = 24
# A track whose windows average less presence than this is not named (what sounds is no instrument it knows, or only
# leakage).
MIN_PRESENCE = 0.5
TARGET_PRECISION = 0.93


@dataclass(frozen=True)
class TrackJudgement:
    """What the classifier hears in a track: the score of each class (0 to 1), how sure it is that an instrument it
    names sounds (the mean presence) and how many windows it heard (0: the track is silent, no scores)."""

    scores: dict[str, float]
    presence: float
    windows: int

    def to_dict(self) -> dict:
        return {"scores": {name: round(value, 4) for name, value in self.scores.items()},
                "presence": round(self.presence, 4), "windows": self.windows}


@dataclass(frozen=True)
class TrackName:
    """The name the classifier gives a track: a head of the taxonomy (an instrument or a family) and its score."""

    head: str
    confidence: float

    def to_dict(self) -> dict:
        return {"head": self.head, "confidence": round(self.confidence, 3)}


def targets_of(head: str) -> tuple[str, ...]:
    """The classes a sound of `head` is: the head itself if it is a class, and every family above it that is one."""
    return tuple(name for name in (head, *ancestors(head)) if name in CLASSES)


def select_windows(signal: np.ndarray) -> np.ndarray:
    """The windows of a mono signal at SAMPLE_RATE that sound (see ACTIVE_WINDOW_RANGE_DB), evenly picked up to
    MAX_WINDOWS, shaped (windows, WINDOW_SAMPLES). A signal shorter than a window is padded with silence; one with no
    window above SILENT_WINDOW_DBFS has none."""
    if len(signal) < WINDOW_SAMPLES:
        signal = np.pad(signal, (0, WINDOW_SAMPLES - len(signal)))
    windows = signal[: len(signal) // WINDOW_SAMPLES * WINDOW_SAMPLES].reshape(-1, WINDOW_SAMPLES)
    levels = 10 * np.log10(np.mean(windows.astype(np.float64) ** 2, axis=1) + 1e-12)
    active = np.flatnonzero((levels >= levels.max() - ACTIVE_WINDOW_RANGE_DB) & (levels >= SILENT_WINDOW_DBFS))
    if len(active) > MAX_WINDOWS:
        active = active[np.linspace(0, len(active) - 1, MAX_WINDOWS).round().astype(int)]
    return windows[active].astype(np.float32)


def track_patches(windows: np.ndarray) -> np.ndarray:
    """What the network hears of each window (windows x 2 x MEL_BANDS x PATCH_FRAMES, float32 from 0 to 1): the mel
    spectrum in dB against the window's loudest bin over LEVEL_RANGE_DB (lower is silence), and how much each bin grows
    from the previous frame over RISE_RANGE_DB (the attacks)."""
    import librosa

    if not len(windows):
        return np.zeros((0, 2, MEL_BANDS, PATCH_FRAMES), np.float32)
    mel = librosa.feature.melspectrogram(y=np.asarray(windows, dtype=np.float32), sr=SAMPLE_RATE, n_fft=FFT_SIZE,
                                         hop_length=HOP_LENGTH, n_mels=MEL_BANDS, fmin=MEL_LOW_HZ, fmax=MEL_HIGH_HZ,
                                         power=2.0)[..., :PATCH_FRAMES]
    decibels = 10 * np.log10(mel + 1e-10)
    loudest = decibels.max(axis=(1, 2), keepdims=True)
    floored = np.maximum(decibels, loudest - LEVEL_RANGE_DB)  # what lies under the level range is silence
    level = (floored - loudest) / LEVEL_RANGE_DB + 1.0
    rise = np.clip(np.diff(floored, axis=2, prepend=floored[..., :1]) / RISE_RANGE_DB, 0.0, 1.0)
    return np.stack([level, rise], axis=1).astype(np.float32)


def read_track(path: Path) -> np.ndarray:
    """The track as a mono signal at SAMPLE_RATE."""
    import librosa
    import soundfile

    audio, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    mono = audio.mean(axis=1)
    return librosa.resample(mono, orig_sr=rate, target_sr=SAMPLE_RATE) if rate != SAMPLE_RATE else mono


def aggregate(probabilities: np.ndarray, presence: np.ndarray, classes: tuple[str, ...]) -> TrackJudgement:
    """The track's judgement from its windows': each class's probability averaged with the presence of each window as
    its weight (plain average if no window has any), and the mean presence."""
    if not len(probabilities):
        return TrackJudgement({}, 0.0, 0)
    weights = presence if float(presence.sum()) > 1e-6 else np.ones_like(presence)
    mean = (probabilities * weights[:, None]).sum(axis=0) / weights.sum()
    return TrackJudgement({name: float(value) for name, value in zip(classes, mean, strict=True)},
                          float(presence.mean()), len(probabilities))


def judge_track(classifier: SoundClassifier, signal: np.ndarray) -> TrackJudgement:
    """What the classifier hears in a mono signal at SAMPLE_RATE."""
    judgement = classifier.judge(track_patches(select_windows(signal)))
    return aggregate(judgement.probabilities, judgement.presence, classifier.classes)


def name_track(judgement: TrackJudgement, thresholds: dict[str, float]) -> TrackName | None:
    """The instrument with the highest score among those that reach their threshold; without one, the narrowest family
    that reaches its own (FAMILIES order); None if nothing does or the presence is under MIN_PRESENCE."""
    if judgement.presence < MIN_PRESENCE:
        return None
    for group in (INSTRUMENTS, FAMILIES):
        reached = [(name, judgement.scores[name]) for name in group
                   if name in judgement.scores and judgement.scores[name] >= thresholds.get(name, 2.0)]
        if reached:
            head, score = reached[0] if group is FAMILIES else max(reached, key=lambda pair: pair[1])
            return TrackName(head, score)
    return None


def class_thresholds(classifier: SoundClassifier) -> dict[str, float]:
    return {name: float(value) for name, value in zip(classifier.classes, classifier.thresholds, strict=True)}


@lru_cache(maxsize=1)
def load_classifier() -> SoundClassifier:
    """The classifier, its weights downloaded and verified the first time (CodedError `model-download` or
    `model-hash` if that fails)."""
    weights, = ensure_model_files(list(load_models()[MODEL_ID].files), models_directory())
    return SoundClassifier.from_file(weights, CLASSES)
