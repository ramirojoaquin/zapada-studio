"""Labeled percussion clips made from the one-shot banks of scripts/percussion_sources.py, for
scripts/train-percussion-classifier.py and scripts/evaluate-percussion.py.

A clip is either a piece of a recorded drum performance with up to 3 instruments played over it, or a few seconds
of a style (Latin, orchestral, hand, kit, electronic or any mix) played by a few instruments, each one from a source
and with 1 to 3 of its one-shots, on a groove with accents, humanized timing and pitch shifts of up to 2 semitones.
Then, like a separated drums track, it may get pitched leakage, percussion the table does not name (OTHER),
equalization, filters, compression, reverb, separation artifacts and noise.

`clip_examples` turns a clip into what the classifier learns from: the app's onsets (`percussion_hits`), the patch at
each one and its labels: the classes that start within MATCH_SECONDS of it, and whether any percussion starts there.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import soundfile
from percussion_sources import CLASSES, LEAKAGE, OTHER, SAMPLE_RATE, Bank, Recording

from zapada.transcription import percussion_hits

CLIP_SECONDS = 6.0
MATCH_SECONDS = 0.03
VALIDATION_SHARE = 0.15
SPLIT_SEED = 11
# Instruments: the classes one player plays (a conga player plays open and muted strokes).
INSTRUMENTS = {
    "congas": ("conga-open", "conga-muted"), "bongos": ("bongo",), "timbales": ("timbale",), "cowbell": ("cowbell",),
    "claves": ("claves",), "guiro": ("guiro-short", "guiro-long"), "shaker": ("shaker",), "cabasa": ("cabasa",),
    "agogo": ("agogo",), "wood-block": ("wood-block",), "tambourine": ("tambourine",), "timpani": ("timpani",),
    "concert-bass-drum": ("kick",), "snare": ("snare",), "cymbals": ("crash",), "triangle": ("triangle-open",
    "triangle-muted"), "mallets": ("mallets",), "bells": ("bells",), "gong": ("gong",), "hand-drum": ("hand-drum",),
    "cajon": ("cajon",), "clap": ("clap",), "kick": ("kick",), "hihat": ("hihat-closed", "hihat-open",
    "hihat-pedal"), "toms": ("tom",), "ride": ("ride", "ride-bell"), "side-stick": ("side-stick",),
    "steelpan": ("steelpan",), "other": (OTHER,),
}
STYLES = {
    "latin": ("congas", "bongos", "timbales", "cowbell", "claves", "guiro", "shaker", "cabasa", "agogo", "wood-block",
              "tambourine", "kick", "clap"),
    "orchestral": ("timpani", "concert-bass-drum", "snare", "cymbals", "triangle", "tambourine", "mallets", "bells",
                   "gong", "wood-block"),
    "hand": ("hand-drum", "cajon", "bongos", "congas", "tambourine", "shaker", "clap", "agogo", "wood-block",
             "steelpan"),
    "kit": ("kick", "snare", "hihat", "toms", "cymbals", "ride", "side-stick", "tambourine", "cowbell", "clap"),
    "electronic": ("kick", "snare", "clap", "hihat", "toms", "cowbell", "claves", "congas", "side-stick", "shaker"),
    "any": tuple(name for name in INSTRUMENTS if name != "other"),
}
# Instruments that play over a recorded drum kit.
BESIDE_KIT = ("congas", "bongos", "timbales", "cowbell", "claves", "guiro", "shaker", "cabasa", "agogo", "wood-block",
              "tambourine", "clap", "hand-drum", "cajon", "triangle", "bells", "other")
RECORDING_SHARE = 0.25
STYLE_WEIGHTS = {"latin": 0.22, "orchestral": 0.16, "hand": 0.18, "kit": 0.14, "electronic": 0.12, "any": 0.18}


@dataclass
class Clip:
    """The audio and its events: (time in seconds, label)."""

    audio: np.ndarray
    events: list[tuple[float, str]]


class Library:
    """The one-shots of some banks, by label and by source, and recorded performances."""

    def __init__(self, banks: list[Bank], recordings: list[Recording] | None = None):
        self.recordings = recordings or []
        # A label with alternatives ("hand-drum|tom", a sound that is fairly any of them) is found by its first one.
        self.by_label: dict[str, list[tuple[str, np.ndarray, str]]] = {}
        for bank in banks:
            for clip, label in zip(bank.clips, bank.labels, strict=True):
                self.by_label.setdefault(label.split("|")[0], []).append((bank.source, clip, label))

    def has(self, label: str) -> bool:
        return bool(self.by_label.get(label))

    def pick(self, label: str, source: str | None, rng: np.random.Generator) -> tuple[np.ndarray, str]:
        """A one-shot of `label` and its full label, from `source` 3 times in 4 when that source has it."""
        shots = self.by_label[label]
        own = [(shot, full) for name, shot, full in shots if name == source]
        pool = own if own and rng.random() < 0.75 else [(shot, full) for _, shot, full in shots]
        shot, full = pool[int(rng.integers(len(pool)))]
        return shot.astype(np.float32), full


def split_banks(banks: list[Bank]) -> tuple[list[Bank], list[Bank]]:
    """Each bank cut in 2 by one-shot, always the same way: the training part and, with VALIDATION_SHARE of each
    label, the validation part (never trained on: the classifier's thresholds and the transcription's rules are tuned
    on it)."""
    first, second = [], []
    for bank in banks:
        rng = np.random.default_rng([SPLIT_SEED, sum(map(ord, bank.source))])
        keep, held = Bank(bank.source), Bank(bank.source)
        for label in sorted(set(bank.labels)):
            indices = [index for index, name in enumerate(bank.labels) if name == label]
            rng.shuffle(indices)
            cut = round(len(indices) * VALIDATION_SHARE) if len(indices) >= 4 else 0
            for position, index in enumerate(indices):
                (held if position < cut else keep).clips.append(bank.clips[index])
                (held if position < cut else keep).labels.append(label)
        first.append(keep)
        second.append(held)
    return first, second


def shifted(shot: np.ndarray, semitones: float) -> np.ndarray:
    """The one-shot resampled `semitones` up (shorter) or down (longer)."""
    if abs(semitones) < 0.05:
        return shot
    ratio = 2 ** (semitones / 12)
    positions = np.arange(0, shot.size - 1, ratio)
    return np.interp(positions, np.arange(shot.size), shot).astype(np.float32)


def groove(rng: np.random.Generator, steps: int, density: float) -> np.ndarray:
    pattern = rng.random(steps) < density
    if not pattern.any():
        pattern[int(rng.integers(steps))] = True
    return pattern


def make_clip(library: Library, rng: np.random.Generator, seconds: float = CLIP_SECONDS) -> Clip:
    """A clip of a random style, or a piece of a recorded performance with up to 3 instruments over it; see the
    module's docstring."""
    length = int(seconds * SAMPLE_RATE)
    audio = np.zeros(length + int(2 * SAMPLE_RATE), dtype=np.float32)
    events: list[tuple[float, str]] = []
    if library.recordings and rng.random() < RECORDING_SHARE:
        recording = library.recordings[int(rng.integers(len(library.recordings)))]
        start = rng.uniform(0, max(0.0, recording.seconds - seconds))
        excerpt, rate = soundfile.read(str(recording.path), frames=length, start=int(start * SAMPLE_RATE),
                                       dtype="float32", always_2d=True)
        if rate != SAMPLE_RATE:
            raise ValueError(f"{recording.path}: {rate} Hz, not {SAMPLE_RATE}")
        excerpt = excerpt.mean(axis=1)
        audio[:excerpt.size] = excerpt / (np.abs(excerpt).max() + 1e-9) * 10 ** (rng.uniform(-6, 0) / 20)
        events = [(time - start, label) for time, label in recording.events if start <= time < start + seconds]
        style_instruments = BESIDE_KIT
        count = int(rng.integers(0, 4))
    else:
        style = rng.choice(list(STYLE_WEIGHTS), p=np.array(list(STYLE_WEIGHTS.values())) / sum(STYLE_WEIGHTS.values()))
        style_instruments = STYLES[style]
        count = int(rng.integers(1, 8))
    available = [name for name in style_instruments if name != "other"
                 and any(library.has(label) for label in INSTRUMENTS[name])]
    chosen = list(rng.choice(available, size=min(count, len(available)), replace=False)) if available else []
    if rng.random() < 0.3 and library.has(OTHER):
        chosen.append("other")
    sources = sorted({name for shots in library.by_label.values() for name, _, _ in shots})
    main_source = sources[int(rng.integers(len(sources)))]
    play_instruments(library, rng, chosen, main_source, audio, events, seconds)
    if rng.random() < 0.35 and library.has(LEAKAGE):
        for _ in range(int(rng.integers(2, 12))):
            shot, _ = library.pick(LEAKAGE, None, rng)
            first = int(rng.uniform(0, seconds) * SAMPLE_RATE)
            audio[first:first + shot.size] += 10 ** (rng.uniform(-34, -10) / 20) * shot[:audio.size - first]
            events.append((first / SAMPLE_RATE, LEAKAGE))
    audio = augment(audio[:length], rng)
    return Clip(audio, sorted(events))


def play_instruments(library: Library, rng: np.random.Generator, chosen: list[str], main_source: str,
                     audio: np.ndarray, events: list[tuple[float, str]], seconds: float) -> None:
    """Adds to `audio` (and `events`) a groove of each chosen instrument: 1 to 3 of its one-shots, pitch shifted up
    to 2 semitones, on a cycle of 8 or 16 steps with accents, humanized timing and its own level."""
    beat = 60.0 / rng.uniform(70, 170)
    step = beat / (3 if rng.random() < 0.2 else 4)
    swing = rng.uniform(0, 0.25) * step if rng.random() < 0.3 else 0.0
    steps = int(seconds / step)
    for name in chosen:
        labels = [label for label in INSTRUMENTS[name] if library.has(label)]
        shots = []
        for label in labels:
            for _ in range(int(rng.integers(1, 4))):
                shot, full = library.pick(label, main_source, rng)
                shots.append((full, shifted(shot, rng.uniform(-2, 2)) * rng.uniform(0.6, 1.0)))
        density = rng.uniform(0.08, 0.6) if name not in ("hihat", "shaker", "cabasa") else rng.uniform(0.3, 1.0)
        cycle = groove(rng, int(rng.choice([8, 16])), density)
        level_db = rng.uniform(-14, 0)
        for index in range(steps):
            if not cycle[index % cycle.size] or rng.random() < 0.1:
                continue
            label, shot = shots[int(rng.integers(len(shots)))]
            time = index * step + (swing if index % 2 else 0.0) + rng.normal(0, 0.008) + rng.uniform(0, 0.05)
            if time < 0 or time >= seconds:
                continue
            first = int(time * SAMPLE_RATE)
            gain = 10 ** ((level_db + rng.uniform(-14, 0)) / 20)
            audio[first:first + shot.size] += gain * shot[:audio.size - first]
            events.append((float(time), label))


def augment(audio: np.ndarray, rng: np.random.Generator, rate: int = SAMPLE_RATE) -> np.ndarray:
    """Equalization, filters, compression, reverb, separation artifacts, noise and level, each at random (`rate`: the
    audio's sample rate; scripts/track_examples.py uses it at the track classifier's)."""
    spectrum = np.fft.rfft(audio)
    frequencies = np.maximum(np.fft.rfftfreq(audio.size, 1 / rate), 20.0)
    gain_db = rng.uniform(-6, 6) * np.log10(frequencies / 1000)
    for _ in range(int(rng.integers(0, 3))):
        center, width = np.exp(rng.uniform(np.log(80), np.log(12000))), rng.uniform(0.3, 1.5)
        gain_db += rng.uniform(-9, 9) * np.exp(-0.5 * (np.log2(frequencies / center) / width) ** 2)
    if rng.random() < 0.3:
        gain_db -= 24 * np.clip(np.log2(frequencies / rng.uniform(4000, min(16000, rate / 2))), 0, None)
    if rng.random() < 0.2:
        gain_db -= 24 * np.clip(np.log2(rng.uniform(40, 200) / frequencies), 0, None)
    audio = np.fft.irfft(spectrum * 10 ** (gain_db / 20), n=audio.size).astype(np.float32)
    if rng.random() < 0.4:
        envelope = signal.lfilter([0.01], [1, -0.99], np.abs(audio)) + 1e-6
        threshold = np.percentile(envelope, rng.uniform(50, 90))
        ratio = rng.uniform(2, 8)
        audio = audio * np.minimum(1.0, (envelope / threshold) ** (1 / ratio - 1)).astype(np.float32)
    if rng.random() < 0.5:
        rt60 = rng.uniform(0.15, 1.2)
        tail = np.arange(int(rt60 * rate)) / rate
        response = rng.normal(0, 1, tail.size) * np.exp(-6.9 * tail / rt60)
        response = response / np.sqrt(np.sum(response ** 2))
        wet = signal.fftconvolve(audio, response)[:audio.size]
        audio = audio + 10 ** (rng.uniform(-20, -4) / 20) * wet.astype(np.float32)
    if rng.random() < 0.3:
        _, _, stft = signal.stft(audio, nperseg=2048, noverlap=1536)
        magnitude = np.abs(stft)
        floor = np.percentile(magnitude, rng.uniform(40, 80))
        stft = stft * np.where(magnitude < floor, rng.uniform(0.0, 0.3), 1.0)
        audio = signal.istft(stft, nperseg=2048, noverlap=1536)[1][:audio.size].astype(np.float32)
    peak = float(np.abs(audio).max()) + 1e-9
    audio = audio + rng.normal(0, 1, audio.size).astype(np.float32) * peak * 10 ** (rng.uniform(-75, -40) / 20)
    return (audio / (np.abs(audio).max() + 1e-9) * 10 ** (rng.uniform(-20, -1) / 20)).astype(np.float32)


def onset_frames(audio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The app's onsets of the clip and its mel spectrum."""
    mel = percussion_hits.mel_power(audio)
    frames, _strengths = percussion_hits.find_onsets(mel)
    return frames, mel


def clip_examples(clip: Clip) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The patch of each onset of the clip (float16), its classes (onsets x CLASSES, 0 or 1; every alternative of a
    label with several) and whether percussion starts there (0 or 1)."""
    frames, mel = onset_frames(clip.audio)
    times = frames * percussion_hits.HOP_LENGTH / SAMPLE_RATE
    targets = np.zeros((len(frames), len(CLASSES)), dtype=np.uint8)
    present = np.zeros(len(frames), dtype=np.uint8)
    starts = np.array([time for time, _ in clip.events])
    for row, time in enumerate(times):
        for index in np.flatnonzero(np.abs(starts - time) <= MATCH_SECONDS):
            label = clip.events[index][1]
            if label == LEAKAGE:
                continue
            present[row] = 1
            for single in label.split("|"):
                if single != OTHER:
                    targets[row, CLASSES.index(single)] = 1
    patches = percussion_hits.onset_patches(mel, frames).astype(np.float16)
    return patches, targets, present
