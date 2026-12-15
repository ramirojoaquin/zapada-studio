"""Suggested names for the family tracks of a separation ("Winds", "Strings", "Brass"), from what EfficientAT hears.

EfficientAT (the AudioSet classifier `curate-stems` already uses for the drums) scores each kept family track; here is
the rule that turns those scores into a suggestion. It never renames anything: the Tracks panel asks the user
(docs/app.md, "Naming the tracks"). Without PyTorch or Qt: the engine (`engines/separation/track_names.py`) listens
to the audio and this module does the arithmetic, so the rule is tested with fake scores.

The numbers come from the measurement of docs/app.md ("Naming the tracks (measured)"): per window, the highest sigmoid
of the AudioSet classes of each label divided by the sum over the labels, averaged over the windows that sound.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from zapada.separation.curation import TAXONOMY, is_descendant

# Family heads of the Mega whose track, when it stays whole (no children), is offered a name.
SUGGESTIBLE_FAMILIES = ("strings", "bowed_strings", "wind", "woodwind", "brass")
# Confidence (the share of the winning label in the normalized scores) from which a name is suggested: the one that
# gave 90 % precision on the 156 parts the app's own separation left from the URMP pieces (docs/app.md). The clean
# tracks reached it at 0.65 and the 23 family-only parts at 0.89, with 2 of them above.
SUGGESTION_MIN_CONFIDENCE = 0.79

# Windows read by the engine (the same as in the measurement): 10 s of audio at 32 kHz, the first 60 s of the track,
# only those within 20 dB of the loudest and above -60 dBFS, at most 12.
SAMPLE_RATE = 32000
WINDOW_SECONDS = 10
MAX_SECONDS = 60
ACTIVE_WINDOW_RANGE_DB = 20.0
SILENT_WINDOW_DBFS = -60.0
MAX_WINDOWS = 12

# Label of the scores -> (head of the taxonomy it names, or None if it never renames a track; the AudioSet classes
# of EfficientAT that mean it, none if AudioSet has no class for it). The 29 labels of the measurement: the
# normalization needs all of them.
LABELS: dict[str, tuple[str | None, tuple[int, ...]]] = {
    "piano": ("piano", (153, 154)),
    "organ": ("organ", (155, 156, 157)),
    "synthesizer": ("synth", (158,)),
    "harpsichord": ("harpsichord", (160,)),
    "accordion": ("accordion", (209,)),
    "harp": ("harp", (199,)),
    "guitar": (None, (140, 141, 143, 144)),
    "bass-guitar": ("bass", (142,)),
    "ukulele": ("ukulele", (151,)),
    "mandolin": ("mandolin", (149,)),
    "banjo": ("banjo", (147,)),
    "violin": ("violin", (191,)),
    "viola": ("viola", ()),
    "cello": ("cello", (193,)),
    "double-bass": ("double-bass", (194,)),
    "flute": ("flute", (196,)),
    "oboe": ("oboe", ()),
    "clarinet": ("clarinet", (198,)),
    "bassoon": ("bassoon", ()),
    "saxophone": ("saxophone", (197,)),
    "trumpet": ("trumpet", (187,)),
    "french-horn": ("french-horn", (186,)),
    "trombone": ("trombone", (188,)),
    "tuba": ("tuba", ()),
    "harmonica": ("harmonica", (208,)),
    "mallets": (None, (180, 181, 182)),
    "drum-kit": (None, (162,)),
    "voice": (None, (27, 32, 33)),
    "choir": (None, (28,)),
}


@dataclass(frozen=True)
class NameSuggestion:
    """What a family track sounds like: the head of the taxonomy (its name and catalog entries are the head's) and
    the confidence of the classifier."""

    head: str
    confidence: float

    def to_dict(self) -> dict:
        return {"head": self.head, "confidence": round(self.confidence, 3)}


def parse_suggestion(raw: dict | None) -> NameSuggestion | None:
    """The suggestion of a curation.json track; None without one. A head the taxonomy does not know is an error
    (ValueError), like a doubt of an unknown kind."""
    if not raw:
        return None
    head = str(raw["head"])
    if head not in TAXONOMY:
        raise ValueError(f"suggestion of an unknown head {head!r}")
    return NameSuggestion(head, float(raw["confidence"]))


def select_windows(signal: np.ndarray) -> np.ndarray:
    """The windows of the first MAX_SECONDS of a mono signal (at SAMPLE_RATE) that sound, evenly picked up to
    MAX_WINDOWS, shaped (windows, samples). A signal shorter than a window is padded with silence; one with no window
    above SILENT_WINDOW_DBFS has none."""
    window = SAMPLE_RATE * WINDOW_SECONDS
    signal = signal[: SAMPLE_RATE * MAX_SECONDS]
    if len(signal) < window:
        signal = np.pad(signal, (0, window - len(signal)))
    windows = signal[: len(signal) // window * window].reshape(-1, window)
    levels = 10 * np.log10(np.mean(windows.astype(np.float64) ** 2, axis=1) + 1e-12)
    active = np.flatnonzero((levels >= levels.max() - ACTIVE_WINDOW_RANGE_DB) & (levels >= SILENT_WINDOW_DBFS))
    if len(active) > MAX_WINDOWS:
        active = active[np.linspace(0, len(active) - 1, MAX_WINDOWS).round().astype(int)]
    return windows[active]


def label_scores(probabilities: np.ndarray) -> dict[str, float]:
    """The mean over the windows of the normalized score of each label. `probabilities` are the sigmoids of the 527
    AudioSet classes, shaped (windows, 527); a label scores its highest class (0 if it has none)."""
    per_label = np.stack([probabilities[:, list(classes)].max(axis=1) if classes else np.zeros(len(probabilities))
                          for _, classes in LABELS.values()], axis=1)
    normalized = per_label / np.maximum(per_label.sum(axis=1, keepdims=True), 1e-9)
    return {label: round(float(value), 4) for label, value in zip(LABELS, normalized.mean(axis=0), strict=True)}


def suggest_name(family_head: str, scores: dict[str, float]) -> NameSuggestion | None:
    """The instrument a family track sounds like: the label with the highest score if it reaches
    SUGGESTION_MIN_CONFIDENCE and names a head inside the family (a Winds track is never a violin). None otherwise,
    or without scores (a track with no window that sounds)."""
    if not scores:
        return None
    label, confidence = max(scores.items(), key=lambda pair: pair[1])
    head = LABELS.get(label, (None, ()))[0]
    if head is None or confidence < SUGGESTION_MIN_CONFIDENCE or not is_descendant(head, family_head):
        return None
    return NameSuggestion(head, confidence)


def attach_suggestions(units: list[dict], naming: dict | None) -> None:
    """Sets (or removes) the `suggestion` of each unit that is a whole family track (`kind` "track" with a head of
    SUGGESTIBLE_FAMILIES, not doubtful), from the scores `naming` holds per track key."""
    scored = (naming or {}).get("tracks", {})
    for unit in units:
        track = unit["track"]
        track.pop("suggestion", None)
        if unit.get("kind") != "track" or track["head"] not in SUGGESTIBLE_FAMILIES or track.get("doubtful"):
            continue
        suggestion = suggest_name(track["head"], scored.get(track["key"], {}).get("scores", {}))
        if suggestion is not None:
            track["suggestion"] = suggestion.to_dict()


def family_candidates(family_head: str) -> tuple[str, ...]:
    """The heads a family track can be named, to choose another one: the specific heads under it (Winds: flute,
    clarinet, oboe, bassoon, saxophone, trumpet, trombone, French horn, tuba), in the order of the taxonomy."""
    return tuple(head for head, entry in TAXONOMY.items()
                 if not entry.is_family and is_descendant(head, family_head))
