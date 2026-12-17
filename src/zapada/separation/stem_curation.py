"""Curation thresholds, sensitivity levels and the curation of the 6 BS-Roformer-SW tracks, read without numpy.

The stage curate-stems measures each SW track against the mix and sends the empty ones and the leaks to Discarded with
the same rules as the heads of the Mega (zapada.separation.curation); it also classifies the drums track as a drum kit
or percussion (EfficientAT). This module reads that part of curation.json with the user's decisions applied, so the
pipeline, the engines and the app know which tracks stayed without loading numpy (docs/formats.md, "Curation").
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path

from zapada.errors import CodedError
from zapada.formats import CURATION_VERSION, check_format, is_outdated_format
from zapada.separation.stems import SILENT_STEM_DBFS, StemsManifest

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Thresholds:
    """The curation thresholds. The defaults are the "normal" sensitivity."""

    empty_level_db: float = -15.0  # level relative to the pass input below which a head is empty
    active_floor_db: float = 20.0  # a frame is active if it is above the input level minus this
    empty_active_pct: float = 3.0  # % of the song with active frames below which a head is empty
    cluster_similarity: float = 0.85  # mean similarity from which two sources are the same
    child_min_share: float = 0.05  # share of the family energy a child must bring to count
    explained_min: float = 0.70  # share of the family the children must explain to subdivide it
    shadow_containment: float = 0.90  # share of the weak head's energy that falls where the strong one sounds as loud
    shadow_gap_db: float = 3.0  # how much lower the weak head must be to be a leak of the strong one


# Sensitivity of the curation, from the strictest (the default thresholds) to the most permissive: each level keeps
# fainter tracks. Only the emptiness and the leak rules change; the fusion by similarity and the family and child
# rules are the same in every level (measured by ear on 12 works, docs/formats.md, "Sensitivity and curating again").
SENSITIVITY_NORMAL = "normal"
SENSITIVITY_OVERRIDES: dict[str, dict[str, float]] = {
    SENSITIVITY_NORMAL: {},
    "high": {"empty_level_db": -22.0, "empty_active_pct": 1.0},
    "very-high": {"empty_level_db": -28.0, "empty_active_pct": 1.0, "active_floor_db": 28.0},
    "highest": {"empty_level_db": -28.0, "empty_active_pct": 1.0, "active_floor_db": 28.0,
                "shadow_containment": 0.97, "shadow_gap_db": 6.0},
}
SENSITIVITIES = tuple(SENSITIVITY_OVERRIDES)
DEFAULT_SENSITIVITY = SENSITIVITY_NORMAL


def thresholds_for(sensitivity: str) -> Thresholds:
    """The thresholds of the Mega heads at a sensitivity level; an unknown level is a programming error
    (ValueError)."""
    if sensitivity not in SENSITIVITY_OVERRIDES:
        raise ValueError(f"unknown sensitivity {sensitivity!r}")
    return replace(Thresholds(), **SENSITIVITY_OVERRIDES[sensitivity])


# The SW tracks have their own scale: they are measured against the whole mix, the Mega heads against their pass.
# Measured without listening on 10 works, the real SW tracks sit between -4 and -24 dB from the mix (a guitar at -15
# and drums at -17 in a quintet, a guitar at -24 in a film score) and the clearly empty ones below -45 (-47 to -111).
# Normal hides a SW track only below -30 dB or with almost no activity, as close as it gets to an absolute rule
# (-50 dBFS); each higher level lowers that floor and never drops a track that a lower level keeps.
STEM_EMPTY_LEVEL_DB = {SENSITIVITY_NORMAL: -30.0, "high": -40.0, "very-high": -50.0, "highest": -60.0}
# A frame of a SW track is active if it is above the level floor minus this margin (from the mix): a track right at
# the floor still counts as active where it plays.
STEM_ACTIVE_MARGIN_DB = 10.0
STEM_EMPTY_ACTIVE_PCT = {SENSITIVITY_NORMAL: 1.0, "high": 0.5, "very-high": 0.5, "highest": 0.5}
# A SW track at or above this level from the mix is never a leak of another one: only the quieter ones (between the
# floor and here) can be a shadow of a louder track.
STEM_LEAK_CEILING_DB = -15.0


def stem_thresholds_for(sensitivity: str) -> Thresholds:
    """The thresholds of the 6 SW tracks at a sensitivity level: their own emptiness scale (STEM_EMPTY_LEVEL_DB) and
    the leak rule of the Mega heads at that level."""
    mega = thresholds_for(sensitivity)
    floor = STEM_EMPTY_LEVEL_DB[sensitivity]
    return replace(mega, empty_level_db=floor, active_floor_db=STEM_ACTIVE_MARGIN_DB - floor,
                   empty_active_pct=STEM_EMPTY_ACTIVE_PCT[sensitivity])


# The SW tracks enter the curation as heads of the "mix" pass: their keys are "mix/<track>".
MIX_PASS = "mix"
# Envelopes of the measured tracks (stems/features.npz for the SW tracks, stems/heads/features.npz for the Mega heads):
# what the curation needs to run again at another sensitivity without reading the audio.
FEATURES_FILE_NAME = "features.npz"


def stem_key(stem: str) -> str:
    return f"{MIX_PASS}/{stem}"


def stem_of_key(key: str) -> str | None:
    """The SW track of a curation key ("mix/piano" gives "piano"); None if the key is a head of another pass."""
    prefix, _, stem = key.partition("/")
    return stem if prefix == MIX_PASS and stem else None


# ---------------------------------------------------------------- drum kit or percussion

DRUM_KIT = "drum-kit"
PERCUSSION = "percussion"
# AudioSet classes of EfficientAT the rule reads (mean probability over 10 s windows of the drums track). Programmed
# drums (808s, drum machines, trap hats) hardly sound like an acoustic "Drum kit" to the classifier: on the drums of
# electronic and urban songs it gives "Drum kit" 0.004 to 0.05 but "Drum machine" or "Electronic music" 0.05 to 0.35,
# so those 2 count as a drum kit too (DrumSep splits them well).
ACOUSTIC_KIT_CLASSES = ("Drum kit", "Snare drum", "Bass drum", "Hi-hat", "Cymbal")
ELECTRONIC_KIT_CLASSES = ("Drum machine", "Electronic music")
DRUM_KIT_CLASSES = (*ACOUSTIC_KIT_CLASSES, *ELECTRONIC_KIT_CLASSES)
TIMPANI_CLASS = "Timpani"
SILENCE_CLASS = "Silence"
# The percussion that is not a drum kit, by style (AudioSet has no conga, bongo, timbales, claves or guiro: on the
# synthetic Latin clips of the percussion measurement the claves and the agogo come out as "Wood block" 0.17 to 0.37
# and the cowbell as "Cowbell" 0.04 to 0.29, against a drum kit of 0.01 to 0.05). Each style is the strongest class
# of its group; the percussion side of the rule is the strongest of all.
LATIN_CLASSES = ("Wood block", "Cowbell", "Maraca", "Rattle (instrument)")
ORCHESTRAL_CLASSES = (TIMPANI_CLASS, "Gong", "Tubular bells", "Mallet percussion", "Marimba, xylophone",
                      "Glockenspiel", "Vibraphone")
HAND_PERCUSSION_CLASSES = ("Tabla", "Tambourine", "Steelpan")
PERCUSSION_CLASSES = (*LATIN_CLASSES, *ORCHESTRAL_CLASSES, *HAND_PERCUSSION_CLASSES)
DRUMS_CLASSES = (*DRUM_KIT_CLASSES, *PERCUSSION_CLASSES, SILENCE_CLASS)
# Styles of the drums track (`DrumsVerdict.style`): 2 of a drum kit (DrumSep splits them) and 3 of percussion.
ACOUSTIC_KIT = "acoustic-kit"
ELECTRONIC_KIT = "electronic-kit"
LATIN_PERCUSSION = "latin"
ORCHESTRAL_PERCUSSION = "orchestral"
HAND_PERCUSSION = "hand"
KIT_STYLES = (ACOUSTIC_KIT, ELECTRONIC_KIT)
PERCUSSION_STYLES = {LATIN_PERCUSSION: LATIN_CLASSES, ORCHESTRAL_PERCUSSION: ORCHESTRAL_CLASSES,
                     HAND_PERCUSSION: HAND_PERCUSSION_CLASSES}
# Rule validated on 7 orchestral works: the track is empty if the classifier hears mostly silence or it is very low.
DRUMS_EMPTY_SILENCE = 0.4
DRUMS_EMPTY_LEVEL_DB = -60.0
# Doubtful when the 2 sides are within this factor of each other, or neither is clearly heard. The measured works
# were at least 5 times apart (percussion with timpani 0.24 to 0.63 against a drum kit of 0.009 to 0.07).
DRUMS_DOUBT_RATIO = 2.0
DRUMS_CLEAR_SCORE = 0.02
# Candidates of the "drum kit or percussion?" question, stored by name like the other curation candidates (the
# catalog name of the drum kit and the family name of percussion): the interface translates them.
DRUMS_CANDIDATES = {"Drum kit": DRUM_KIT, "Percussion": PERCUSSION}
# Type of the drums question in the Tracks panel (like the types of zapada.separation.curation.DoubtQuestion).
QUESTION_DRUMS_KIND = "drums-kind"
DRUMS_DOUBT_NAME = "Drum kit or percussion (doubtful)"
# Type of the question of a first-pass track the classifier hears as another instrument than its name says.
QUESTION_STEM_HEARD_KIND = "stem-heard"


@dataclass(frozen=True)
class StemAnswer:
    """The person's answer to "what is this track?": the stored name of the chosen candidate and its catalog
    instrument (None for a family or a name with no sheet)."""

    choice: str
    instrument: str | None


@dataclass(frozen=True)
class DrumsVerdict:
    """What the classifier says about the drums track: drum kit or percussion, whether it is empty and whether the
    difference is too small to decide alone."""

    kind: str
    is_empty: bool
    is_doubtful: bool
    silence_score: float
    style: str = ACOUSTIC_KIT
    percussion_style: str = HAND_PERCUSSION


def strongest(scores: dict[str, float], classes: tuple[str, ...]) -> float:
    return max(float(scores.get(name, 0.0)) for name in classes)


def kit_style(scores: dict[str, float]) -> str:
    """Electronic kit if a programmed drum class beats every acoustic one (808s, drum machines, trap)."""
    is_electronic = strongest(scores, ELECTRONIC_KIT_CLASSES) > strongest(scores, ACOUSTIC_KIT_CLASSES)
    return ELECTRONIC_KIT if is_electronic else ACOUSTIC_KIT


def percussion_style(scores: dict[str, float]) -> str:
    """The style of percussion whose strongest class is the most likely; hand percussion if none is heard (the
    style of the percussion AudioSet does not name: frame drums, djembe, cajon)."""
    style, score = max(((style, strongest(scores, classes)) for style, classes in PERCUSSION_STYLES.items()),
                       key=lambda pair: pair[1])
    return style if score > 0 else HAND_PERCUSSION


def classify_drums(scores: dict[str, float], level_db: float) -> DrumsVerdict:
    """Drum kit if the strongest drum kit class is at least as likely as the strongest percussion class; otherwise
    percussion. `scores` are the mean probabilities of DRUMS_CLASSES (a curation of an older version has fewer: the
    missing ones count as 0) and `level_db` the level of the track relative to the mix. A drum kit is doubtful only
    against timpani, as before the other percussion classes: a real kit's rim clicks and cross-sticks make "Wood block"
    nearly as likely as "Drum kit" (0.17 against 0.18 on a country song of MDB Drums), and the percussion beside a kit
    is found by its transcription anyway; percussion is doubtful against the drum kit."""
    drum_kit = strongest(scores, DRUM_KIT_CLASSES)
    percussion = strongest(scores, PERCUSSION_CLASSES)
    silence = float(scores.get(SILENCE_CLASS, 0.0))
    is_empty = silence > DRUMS_EMPTY_SILENCE or level_db < DRUMS_EMPTY_LEVEL_DB
    kind = DRUM_KIT if drum_kit >= percussion else PERCUSSION
    strong, weak = (drum_kit, float(scores.get(TIMPANI_CLASS, 0.0))) if kind == DRUM_KIT else (percussion, drum_kit)
    is_doubtful = strong < DRUMS_CLEAR_SCORE or strong < weak * DRUMS_DOUBT_RATIO
    style = kit_style(scores) if kind == DRUM_KIT else percussion_style(scores)
    return DrumsVerdict(kind, is_empty, is_doubtful and not is_empty, silence, style, percussion_style(scores))


def drums_empty_reason(verdict: DrumsVerdict, level_db: float) -> str:
    """The text of a drums track the classifier heard as empty (curation data, in English like the other reasons)."""
    if level_db < DRUMS_EMPTY_LEVEL_DB:
        return f"level {level_db:.1f} dB under the mix (minimum {DRUMS_EMPTY_LEVEL_DB:.0f} dB)"
    return f"the classifier hears silence ({verdict.silence_score:.2f}, maximum {DRUMS_EMPTY_SILENCE:.1f})"


# ---------------------------------------------------------------- the SW part of curation.json

@dataclass(frozen=True)
class StemCuration:
    """The SW tracks after the curation and the user's decisions: their level relative to the mix, which went to
    Discarded (raw entries of curation.json) and which the user recovered, and the drums verdict with the user's
    answer to the "drum kit or percussion?" question."""

    sensitivity: str
    input_db: float
    levels: dict[str, float]
    discarded: tuple[dict, ...] = ()
    recovered: frozenset[str] = frozenset()
    drums: DrumsVerdict | None = None
    drums_answer: str | None = None
    naming: dict | None = None  # what the classifier hears in each track (`stem_naming`); None before it listened
    stem_answers: dict[str, StemAnswer] = field(default_factory=dict)  # the answers about the tracks' instruments

    def is_kept(self, stem: str) -> bool:
        """The track is a row of the mixer: the curation kept it or the user recovered it."""
        return stem in self.recovered or all(entry["stem_name"] != stem for entry in self.discarded)

    def discarded_entries(self) -> tuple[dict, ...]:
        """The discarded tracks the user has not recovered."""
        return tuple(entry for entry in self.discarded if entry["stem_name"] not in self.recovered)

    @property
    def is_drums_doubtful(self) -> bool:
        return self.drums is not None and self.drums.is_doubtful and self.drums_answer is None

    @property
    def drums_kind(self) -> str:
        """DRUM_KIT or PERCUSSION: the user's answer, otherwise the classifier's (a drum kit without a verdict)."""
        if self.drums_answer is not None:
            return self.drums_answer
        return self.drums.kind if self.drums is not None else DRUM_KIT

    @property
    def is_percussion(self) -> bool:
        return self.drums_kind == PERCUSSION

    @property
    def confirmed_drums_kind(self) -> str:
        """DRUM_KIT or PERCUSSION when the drums are kept and the classifier or the user settled what they are; empty
        while it is unknown (no verdict, discarded, or the question "drum kit or percussion?" still open)."""
        if self.drums is None or not self.is_kept("drums") or self.is_drums_doubtful:
            return ""
        return self.drums_kind

    @property
    def drums_style(self) -> str:
        """The style of the drums after the user's answer: the classifier's kit style for a drum kit, its percussion
        style for percussion (`ACOUSTIC_KIT`, `ELECTRONIC_KIT`, `LATIN_PERCUSSION`, `ORCHESTRAL_PERCUSSION` or
        `HAND_PERCUSSION`)."""
        if self.drums is None:
            return ACOUSTIC_KIT if not self.is_percussion else HAND_PERCUSSION
        if self.is_percussion:
            return self.drums.percussion_style
        return self.drums.style if self.drums.kind == DRUM_KIT else ACOUSTIC_KIT


def stem_curation_from_payload(payload: dict) -> StemCuration | None:
    """The SW part of a curation.json already read, with the user's decisions; None if it has none (curate-stems did
    not run yet)."""
    mix = payload.get("mix")
    if not mix:
        return None
    discarded = tuple({**entry, "stem_name": stem_of_key(str(entry["key"]))} for entry in mix["discarded"])
    recovered, drums_answer, stem_answers = set(), None, {}
    for decision in payload.get("user_decisions", []):
        stem = stem_of_key(str(decision.get("key", "")))
        if stem is None:
            continue
        if decision["action"] == "recover":
            recovered.add(stem)
        elif decision["action"] == "remove":
            recovered.discard(stem)
        elif decision["action"] == "answer" and stem == "drums":
            drums_answer = DRUMS_CANDIDATES.get(str(decision.get("choice")))
        elif decision["action"] == "answer":
            stem_answers[stem] = StemAnswer(str(decision["choice"]), decision.get("instrument"))
    drums = payload.get("drums")
    verdict = classify_drums(drums["scores"], float(drums["level_db"])) if drums else None
    return StemCuration(str(payload.get("sensitivity", DEFAULT_SENSITIVITY)), float(mix["input_db"]),
                        {str(stem["stem"]): float(stem["level_db"]) for stem in mix["stems"]}, discarded,
                        frozenset(recovered), verdict, drums_answer, mix.get("naming"), stem_answers)


def read_curation_document_or_none(path: Path) -> dict | None:
    """curation.json as stored; None if it is missing or cannot be read (reading the state of the steps must not
    break the window: the steps that read it fail with the error when they run)."""
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def read_stem_curation(path: Path) -> StemCuration | None:
    """The SW curation of a work's curation.json; None if the file or its SW part is missing. A broken file is
    CodedError("curation-unreadable"), one of another version `outdated-format`."""
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error
    check_format(payload, CURATION_VERSION, path)
    try:
        return stem_curation_from_payload(payload)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error


def read_current_stem_curation(path: Path) -> StemCuration | None:
    """The SW curation the work shows: like `read_stem_curation`, but a curation.json of another format counts as none
    (see `curated_tracks.read_current_curated_tracks`). A broken file still raises."""
    try:
        return read_stem_curation(path)
    except CodedError as error:
        if not is_outdated_format(error):
            raise
        LOGGER.info("Showing the tracks of stems.json until the curation is redone: %s", error)
        return None


def read_stem_curation_or_none(path: Path) -> StemCuration | None:
    """Like read_stem_curation, but a broken file counts as no curation: reading the state of the steps must not
    break the window (the steps that read it fail with the error when they run)."""
    try:
        return read_stem_curation(path)
    except CodedError:
        return None


_DRUMS_KIND_CACHE: dict[Path, tuple[tuple[int, int], str]] = {}


def read_confirmed_drums_kind(path: Path) -> str:
    """`StemCuration.confirmed_drums_kind` of the curation.json at `path`, empty if there is none or it is unreadable.
    The interface asks it on every refresh of its rows, so it is read again only when the file changes."""
    try:
        status = path.stat()
    except FileNotFoundError:
        return ""
    except OSError as error:
        LOGGER.warning("Could not read the drums verdict of %s: %s", path, error)
        return ""
    stamp = (status.st_mtime_ns, status.st_size)
    cached = _DRUMS_KIND_CACHE.get(path)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    curation = read_stem_curation_or_none(path)
    kind = "" if curation is None else curation.confirmed_drums_kind
    _DRUMS_KIND_CACHE[path] = (stamp, kind)
    return kind


# Why separate-vocals or separate-drums did not run their model (`skipped_models` of stems.json).
SKIP_DISCARDED_VOCALS = "discarded-vocals"
SKIP_DISCARDED_DRUMS = "discarded-drums"
SKIP_DOUBTFUL_DRUMS = "doubtful-drums"
SKIP_DISCARDED = {"vocals": SKIP_DISCARDED_VOCALS, "drums": SKIP_DISCARDED_DRUMS}
# Every reason a split skips its model for (`skipped_models` of stems.json).
SKIP_REASONS = (SKIP_DISCARDED_VOCALS, SKIP_DISCARDED_DRUMS, SKIP_DOUBTFUL_DRUMS)


def split_skip_reason(curation: StemCuration | None, source: str) -> str:
    """Why the parent track `source` ("vocals" or "drums") is not split into its children ("" if it is): it went to
    Discarded, or the drums are still the question "drum kit or percussion?". A drum kit and percussion are both split
    (percussion names its tracks by their sound, zapada.transcription.percussion_outputs). Without a SW curation
    nothing is skipped."""
    if curation is None:
        return ""
    if not curation.is_kept(source):
        return SKIP_DISCARDED[source]
    if source == "drums" and curation.is_drums_doubtful:
        return SKIP_DOUBTFUL_DRUMS
    return ""


def is_stem_kept(manifest: StemsManifest | None, curation: StemCuration | None, stem: str) -> bool:
    """The SW track exists and the curation keeps it (or the user recovered it). A work not curated yet (curate-stems
    has not run) keeps the tracks above SILENT_STEM_DBFS."""
    entry = manifest.entry(stem) if manifest is not None else None
    if entry is None:
        return False
    return curation.is_kept(stem) if curation is not None else entry.rms_dbfs > SILENT_STEM_DBFS
