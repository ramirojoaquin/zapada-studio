"""A work's mode (solo piano, band or orchestra) and the rule that detects it. Contract in docs/formats.md.

It only uses the standard library so every environment can import it. The detection rule is a pure function over the
CLAP scores and the energy-per-track measurement (detect_mode.py gets them with the engines).
"""
from __future__ import annotations

from dataclasses import dataclass, field

MODE_PIANO_SOLO = "piano_solo"
MODE_BAND = "band"
MODE_ORCHESTRA = "orchestra"
MODES = (MODE_PIANO_SOLO, MODE_BAND, MODE_ORCHESTRA)
# What the user chooses on import: besides the modes, letting the app detect it.
MODE_DETECT = "detect"
MODE_CHOICES = (MODE_DETECT, *MODES)

CHOSEN_BY_USER = "user"
CHOSEN_BY_DETECTION = "detection"

# CLAP label groups: a group's probability is the sum of its labels'.
GROUP_PIANO = "piano"
GROUP_ORCHESTRA = "orchestra"
GROUP_BAND = "many"
CLAP_GROUPS = (GROUP_PIANO, GROUP_ORCHESTRA, GROUP_BAND)
# Labels of each group (those of the detection test on piano, band and orchestra pieces).
CLAP_LABELS = {
    GROUP_PIANO: ("solo piano", "classical piano solo", "a person playing a piano alone", "grand piano recital"),
    GROUP_ORCHESTRA: ("symphony orchestra", "orchestral film score with strings and brass", "string quartet",
                      "orchestra with choir", "cinematic orchestral music"),
    GROUP_BAND: ("rock band with drums and bass", "singer with acoustic guitar", "pop song with vocals and drums",
                 "latin band with percussion and vocals", "piano and singing", "jazz combo", "electronic music",
                 "full band playing live"),
}
# Minimum CLAP probability to consider solo piano (measured on test piano, band and orchestra pieces).
PIANO_MIN_PROBABILITY = 0.6
# With a high CLAP piano score, the separation of a short sample has to confirm it: the piano carries at least this
# share of the energy and the other tracks (voice, bass, drums, guitar) together less than OTHER_STEMS_MAX_SHARE.
PIANO_MIN_STEM_SHARE = 0.5
OTHER_STEMS_MAX_SHARE = 0.15
# If orchestra and band differ by less than this, the detection is doubtful: band stays as a provisional value and the
# import asks the user (candidate_modes).
DOUBTFUL_MARGIN = 0.2
# Tracks that count as "other instruments" in the solo piano check.
OTHER_INSTRUMENT_STEMS = ("vocals", "bass", "drums", "guitar")


@dataclass(frozen=True)
class ModeChoice:
    """A work's mode: `value` is one of MODES; `scores` keeps what the detection measured (empty if the user chose
    it)."""

    value: str
    chosen_by: str
    doubtful: bool = False
    scores: dict = field(default_factory=dict)

    def to_payload(self) -> dict:
        payload: dict = {"value": self.value, "chosen_by": self.chosen_by}
        if self.chosen_by == CHOSEN_BY_DETECTION:
            payload["doubtful"] = self.doubtful
            payload["scores"] = self.scores
        return payload


def read_mode(document: dict) -> ModeChoice | None:
    """The mode saved in obra.json, or None if the work does not have one yet (works from before the modes)."""
    stored = document.get("mode")
    if not isinstance(stored, dict) or stored.get("value") not in MODES:
        return None
    scores = stored.get("scores")
    return ModeChoice(stored["value"], str(stored.get("chosen_by") or CHOSEN_BY_USER), bool(stored.get("doubtful")),
                      scores if isinstance(scores, dict) else {})


def mode_value(document: dict) -> str:
    """The value of the work's mode, or "" if it has none."""
    choice = read_mode(document)
    return choice.value if choice else ""


def stem_shares(energy_by_stem: dict[str, float]) -> dict[str, float]:
    """The share of total energy each track carries (all zero if there is no energy)."""
    total = sum(energy_by_stem.values())
    return {name: (energy / total if total > 0 else 0.0) for name, energy in energy_by_stem.items()}


def is_piano_confirmed(shares: dict[str, float]) -> bool:
    """The piano carries half the energy or more and voice, bass, drums and guitar together less than 15 %."""
    others = sum(shares.get(name, 0.0) for name in OTHER_INSTRUMENT_STEMS)
    return shares.get("piano", 0.0) >= PIANO_MIN_STEM_SHARE and others < OTHER_STEMS_MAX_SHARE


def needs_stem_check(clap: dict[str, float]) -> bool:
    """Only if CLAP sees solo piano is it worth separating a sample to confirm it."""
    return clap.get(GROUP_PIANO, 0.0) >= PIANO_MIN_PROBABILITY


def decide_mode(clap: dict[str, float], shares: dict[str, float] | None) -> ModeChoice:
    """Chooses the mode with each CLAP group's mean probability and, if the piano is a candidate, the energy per track.

    Solo piano requires CLAP piano >= 0.6 and the per-track check (`shares` is None if it was not run). Otherwise
    orchestra is compared against band; with less than DOUBTFUL_MARGIN of difference the detection is doubtful and band
    stays as a provisional value (it loses nothing: it separates and transcribes whatever piano there is) until the user
    answers."""
    scores = {group: round(float(clap.get(group, 0.0)), 4) for group in CLAP_GROUPS}
    report: dict = {"clap": scores}
    if shares is not None:
        report["stem_shares"] = {name: round(value, 4) for name, value in shares.items()}
    if needs_stem_check(scores) and shares is not None and is_piano_confirmed(shares):
        return ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_DETECTION, False, report)
    orchestra, band = scores[GROUP_ORCHESTRA], scores[GROUP_BAND]
    if abs(orchestra - band) < DOUBTFUL_MARGIN:
        return ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, True, report)
    return ModeChoice(MODE_ORCHESTRA if orchestra > band else MODE_BAND, CHOSEN_BY_DETECTION, False, report)


def candidate_modes(choice: ModeChoice) -> tuple[str, ...]:
    """The possible modes according to the detection: the chosen one if it is certain; band and orchestra if it is
    doubtful (the rule only doubts between those two: solo piano requires its per-track check and, if it does not
    pass, is not a candidate)."""
    if choice.doubtful:
        return (MODE_BAND, MODE_ORCHESTRA)
    return (choice.value,)
