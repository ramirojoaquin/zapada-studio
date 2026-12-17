"""Track curation: from the raw output of the 53 head Mega model to the short list a musician sees.

Pure functions (no file reading). Band matrices are power per frame and band, shaped (frames, bands). The thresholds are
documented in docs/formats.md, section on the curation of other.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from zapada.separation.stem_curation import Thresholds
from zapada.separation.stems import OTHERS_STEM, SILENCE_DBFS

if TYPE_CHECKING:
    from zapada.separation.head_evidence import HeadEvidence

# Similarity of each pair of heads, in both orders.
SimilarityMatrix = dict[tuple[str, str], float]

HOP_SECONDS = 0.1
BAND_COUNT = 40
BAND_LOW_HZ = 50.0
BAND_HIGH_HZ = 16000.0
WINDOW_SAMPLES = 8192
# Ceiling of a folded track: if the sum peaks above it, the whole track is lowered (gain_db) so it does not clip.
FOLD_CEILING = 0.98
CURATION_FILE_NAME = "curation.json"

FAMILY_NAMES = {
    "keyboard": "Keyboards",
    "fretted": "Fretted strings",
    "bowed": "Bowed strings",
    "woodwind": "Woodwinds",
    "brass": "Brass",
    "harmonica": "Harmonicas",
    "percussion": "Percussion",
    "voice": "Vocals",
    "generic": "Any part",
}


@dataclass(frozen=True)
class Entry:
    """A model head in the app's taxonomy."""

    name: str
    catalog: str | None  # exact name in catalog.py, or None without a catalog entry
    family: str  # catalog family id
    parent: str | None
    is_family: bool = False
    group: str = ""  # physical group to detect mixes (the family by default)


def _entry(name: str, catalog: str | None, family: str, parent: str | None = None, is_family: bool = False,
           group: str = "") -> Entry:
    return Entry(name, catalog, family, parent, is_family, group or family)


# head -> Entry. Family heads group their children; a mix inside the same tree is not doubtful.
TAXONOMY: dict[str, Entry] = {
    "strings": _entry("Strings", None, "bowed", None, True, "strings"),
    "bowed_strings": _entry("Bowed strings", None, "bowed", "strings", True),
    "violin": _entry("Violin", "Violin", "bowed", "bowed_strings"),
    "viola": _entry("Viola", "Viola", "bowed", "bowed_strings"),
    "cello": _entry("Cello", "Cello", "bowed", "bowed_strings"),
    "double-bass": _entry("Double bass", "Double bass", "bowed", "bowed_strings"),
    "guitar": _entry("Guitars", None, "fretted", "strings", True),
    "acoustic-guitar": _entry("Acoustic guitar", "Guitar", "fretted", "guitar"),
    "electric-guitar": _entry("Electric guitar", "Guitar", "fretted", "guitar"),
    "dobro": _entry("Dobro", None, "fretted", "guitar"),
    "mandolin": _entry("Mandolin", "Mandolin", "fretted", "strings"),
    "banjo": _entry("Banjo", "5-string banjo", "fretted", "strings"),
    "ukulele": _entry("Ukulele", "Ukulele", "fretted", "strings"),
    "sitar": _entry("Sitar", None, "fretted", "strings"),
    "harp": _entry("Harp", "Harp", "keyboard", "strings"),
    "bass": _entry("Bass", "4-string bass", "fretted"),
    "keys": _entry("Keyboards", None, "keyboard", None, True),
    "piano": _entry("Piano", "Piano", "keyboard", "keys"),
    "digital-piano": _entry("Digital piano", "Piano", "keyboard", "keys"),
    "organ": _entry("Organ", "Organ", "keyboard", "keys"),
    "harpsichord": _entry("Harpsichord", "Harpsichord", "keyboard", "keys"),
    "synth": _entry("Synthesizer", "Synthesizer", "keyboard", "keys"),
    "accordion": _entry("Accordion or bandoneon", None, "keyboard", None, False, "free_reed"),
    "harmonica": _entry("Harmonica", "10-hole diatonic harmonica", "harmonica", None, False, "free_reed"),
    "wind": _entry("Winds", None, "woodwind", None, True, "wind"),
    "woodwind": _entry("Woodwinds", None, "woodwind", "wind", True),
    "flute": _entry("Flute", "Flute", "woodwind", "woodwind"),
    "clarinet": _entry("Clarinet", "Clarinet in B flat", "woodwind", "woodwind"),
    "oboe": _entry("Oboe", "Oboe", "woodwind", "woodwind"),
    "bassoon": _entry("Bassoon", "Bassoon", "woodwind", "woodwind"),
    "saxophone": _entry("Saxophone", None, "woodwind", "woodwind"),
    "brass": _entry("Brass", None, "brass", "wind", True),
    "trumpet": _entry("Trumpet", "Trumpet in B flat", "brass", "brass"),
    "trombone": _entry("Trombone", "Tenor trombone", "brass", "brass"),
    "french-horn": _entry("French horn", "French horn in F", "brass", "brass"),
    "tuba": _entry("Tuba", "Tuba", "brass", "brass"),
    "drums": _entry("Drums", "Drum kit", "percussion", "percussion", True),
    "kick": _entry("Kick", "Drum kit", "percussion", "drums"),
    "snare": _entry("Snare", "Drum kit", "percussion", "drums"),
    "hh": _entry("Hi-hat", "Drum kit", "percussion", "drums"),
    "toms": _entry("Toms", "Drum kit", "percussion", "drums"),
    "percussion": _entry("Percussion", None, "percussion", None, True),
    "congas": _entry("Congas", "Congas", "percussion", "percussion"),
    "tambourine": _entry("Tambourine", None, "percussion", "percussion"),
    "triangle": _entry("Triangle", None, "percussion", "percussion"),
    "timpani": _entry("Orchestral timpani", "Orchestral timpani", "percussion", "percussion"),
    "bells": _entry("Bells", None, "percussion", "percussion"),
    "glockenspiel": _entry("Glockenspiel", "Glockenspiel", "percussion", "percussion"),
    "marimba": _entry("Marimba", "Marimba", "percussion", "percussion"),
    "wind-chimes": _entry("Wind chimes", None, "percussion", "percussion"),
    "vocal": _entry("Vocals", None, "voice", None, True),
    "lead-vocal": _entry("Lead vocal", None, "voice", "vocal"),
    "back-vocal": _entry("Backing vocals", "Choir", "voice", "vocal"),
}

# Stem already separated by BS-Roformer SW -> Mega heads that stem already covers (not asked for on "Other").
SEPARATED_COVERS: dict[str, list[str]] = {
    "bass": ["bass", "double-bass"],
    "piano": ["piano", "digital-piano"],
    "guitar": ["guitar", "electric-guitar", "acoustic-guitar"],
    "vocals": ["vocal", "lead-vocal", "back-vocal"],
    "drums": ["drums", "kick", "snare", "hh", "toms"],
}

# Heads whose name is not enough to know the instrument: the user is asked, or the track stays doubtful.
AMBIGUOUS: dict[str, dict] = {
    "accordion": {
        "name": "Accordion or bandoneon (doubtful)",
        "question": "Is it a bandoneon, an accordion or a concertina? They sound alike with bandoneon voices.",
        "candidates": ["Bandoneon", "Button accordion", "Accordion, piano side", "Concertina"],
    },
    "bass": {
        "name": "Bass or double bass (doubtful)",
        "question": "Is it an electric bass or a double bass?",
        "candidates": ["4-string bass", "Double bass"],
    },
    "harpsichord": {
        "name": "Harpsichord (doubtful)",
        "question": "Is it a harpsichord or a plucked-sounding keyboard (piano, guitar or harp)?",
        "candidates": ["Harpsichord", "Piano", "Harp"],
    },
    "viola": {
        "name": "Viola or violin (doubtful)",
        "question": "Is it a viola or a violin playing low?",
        "candidates": ["Viola", "Violin"],
    },
    "oboe": {
        "name": "Oboe or English horn (doubtful)",
        "question": "Is it an oboe or an English horn?",
        "candidates": ["Oboe", "English horn"],
    },
    "harmonica": {
        "name": "Harmonica or melodica (doubtful)",
        "question": "Is it a harmonica or a melodica?",
        "candidates": ["10-hole diatonic harmonica", "12-hole chromatic harmonica", "Melodica"],
    },
}


@dataclass
class Head:
    """A measured head: what reading its wav and its level gives."""

    key: str  # "pass/head"
    head: str
    stem: str
    level_db: float  # relative to the input of the pass
    input_level_db: float  # absolute level of the input of the pass
    band: np.ndarray | None = None
    rms_db: np.ndarray | None = None
    active_seconds: float | None = None
    active_pct: float | None = None


# ---------------------------------------------------------------- signal

def frame_features(signal: np.ndarray, sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    """RMS level in dB per 0.1 s block and power per logarithmic band, of a mono signal."""
    hop = round(sample_rate * HOP_SECONDS)
    frames = (len(signal) - WINDOW_SAMPLES) // hop + 1
    index = np.arange(WINDOW_SAMPLES)[None, :] + hop * np.arange(frames)[:, None]
    spectrum = np.abs(np.fft.rfft(signal[index] * np.hanning(WINDOW_SAMPLES).astype(signal.dtype), axis=1)) ** 2
    freqs = np.fft.rfftfreq(WINDOW_SAMPLES, 1 / sample_rate)
    edges = np.geomspace(BAND_LOW_HZ, BAND_HIGH_HZ, BAND_COUNT + 1)
    band = np.stack([spectrum[:, (freqs >= edges[i]) & (freqs < edges[i + 1])].sum(1) for i in range(BAND_COUNT)], 1)
    blocks = len(signal) // hop
    rms = np.sqrt((signal[: blocks * hop].reshape(blocks, hop) ** 2).mean(1) + 1e-12)
    return 20 * np.log10(rms + 1e-12), band.astype(np.float32)


def active_stats(rms_db: np.ndarray, floor_db: float) -> tuple[float, float]:
    """Seconds and percentage of the song with a level above the floor."""
    active = rms_db > floor_db
    return float(active.sum() * HOP_SECONDS), float(active.mean() * 100)


def empty_reason(head: Head, thresholds: Thresholds) -> str | None:
    """Why the head is empty, or None if it has content."""
    if head.level_db < thresholds.empty_level_db:
        return f"level {head.level_db:.1f} dB under the input (minimum {thresholds.empty_level_db:.0f} dB)"
    if head.active_pct is not None and head.active_pct < thresholds.empty_active_pct:
        return (f"active only {head.active_seconds:.0f} s ({head.active_pct:.1f}% of the song, "
                f"minimum {thresholds.empty_active_pct:.0f}%)")
    return None


def band_similarity(first: np.ndarray, second: np.ndarray) -> float:
    """Cosine between the magnitude envelopes per band over time (1 = the same signal, even if quieter)."""
    frames = min(len(first), len(second))
    first_magnitude, second_magnitude = np.sqrt(first[:frames]), np.sqrt(second[:frames])
    denominator = np.sqrt((first_magnitude ** 2).sum() * (second_magnitude ** 2).sum())
    return float((first_magnitude * second_magnitude).sum() / denominator) if denominator > 0 else 0.0


def similarity_matrix(keys: list[str], bands: dict[str, np.ndarray]) -> SimilarityMatrix:
    matrix = {}
    for i, first in enumerate(keys):
        for second in keys[i + 1:]:
            value = band_similarity(bands[first], bands[second])
            matrix[(first, second)] = matrix[(second, first)] = value
    return matrix


def pair_similarity(matrix: SimilarityMatrix, first: str, second: str) -> float:
    return 1.0 if first == second else matrix[(first, second)]


def cluster_by_similarity(keys: list[str], matrix: SimilarityMatrix, threshold: float) -> list[list[str]]:
    """Average linkage hierarchical clustering: merges pairs while the mean similarity reaches the threshold."""
    clusters = [[key] for key in keys]
    while len(clusters) > 1:
        best, best_pair = threshold, None
        for i, first in enumerate(clusters):
            for j in range(i + 1, len(clusters)):
                mean = np.mean([pair_similarity(matrix, left, right) for left in first for right in clusters[j]])
                if mean >= best:
                    best, best_pair = mean, (i, j)
        if best_pair is None:
            break
        i, j = best_pair
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    return clusters


# ---------------------------------------------------------------- taxonomy

def ancestors(head: str) -> list[str]:
    chain = []
    parent = TAXONOMY[head].parent
    while parent:
        chain.append(parent)
        parent = TAXONOMY[parent].parent
    return chain


def depth(head: str) -> int:
    return len(ancestors(head))


def is_descendant(head: str, ancestor: str) -> bool:
    return ancestor in ancestors(head)


def is_related(first: str, second: str) -> bool:
    return first == second or is_descendant(first, second) or is_descendant(second, first)


def outvoted_heads(members: list[str], heads: dict[str, Head], evidence: HeadEvidence | None) -> set[str]:
    """The members of a cluster that the classifier, on the cluster's audio, hears as another member that is not of
    their kin (the harmonica head of a cluster that sounds like the Woodwinds head): they cannot name it. None without
    evidence."""
    if evidence is None:
        return set()
    return {key for key in members
            if any(not is_related(heads[key].head, heads[other].head)
                   and evidence.prefers(members, heads[other].head, heads[key].head) for other in members)}


def name_cluster(members: list[str], heads: dict[str, Head], matrix: SimilarityMatrix,
                 evidence: HeadEvidence | None = None) -> str:
    """The most specific head that explains the group: a non family head with the highest mean similarity; otherwise
    the deepest family. With the classifier's evidence, only among the members it does not outvote
    (`outvoted_heads`), and an instrument names a cluster that holds its family only if the classifier hears it as
    the first instrument of that family there and does not reject it (otherwise the family names it: the classifier
    is not sure which)."""
    outvoted = outvoted_heads(members, heads, evidence)
    standing = [key for key in members if key not in outvoted] or members
    specific = [key for key in standing if not TAXONOMY[heads[key].head].is_family]
    if evidence is not None:
        families = [heads[key].head for key in standing if TAXONOMY[heads[key].head].is_family]
        specific = [key for key in specific
                    if (not families or not evidence.rejects(members, heads[key].head))
                    and all(evidence.is_first_of_family(members, heads[key].head, family)
                            for family in families if is_descendant(heads[key].head, family))]
    if specific:
        def score(key):
            others = [pair_similarity(matrix, key, other) for other in members if other != key]
            return (round(float(np.mean(others)), 2) if others else 1.0, heads[key].level_db)
        return max(specific, key=score)
    families = [key for key in standing if TAXONOMY[heads[key].head].is_family] or standing
    return max(families, key=lambda key: (depth(heads[key].head), heads[key].level_db))


# Kind of a unit of curation.json: one track, or a group of 2 or more children (a family: Winds, Brass, Strings).
UNIT_TRACK = "track"
UNIT_GROUP = "group"
GROUP_FAMILY = "family"
# Families whose sub-families are distinct families and never one group (decision 6): Winds is written with every
# child that is not empty (Brass, Woodwinds, or an instrument without its family head), and on reading it is
# replaced by them when they are told apart clearly (they explain it at least as much as the split threshold) or it
# is one track otherwise (curated_tracks), never a group.
SPLIT_FAMILY_HEADS = frozenset({"wind"})

QUESTION_AMBIGUOUS = "ambiguous-head"
QUESTION_INDISTINGUISHABLE = "indistinguishable-head"
QUESTION_UNHEARD = "unheard-head"
QUESTION_TEXT = "text"


@dataclass(frozen=True)
class DoubtQuestion:
    """The question of a doubtful track as data, not as a sentence: the interface builds the sentence in its language.

    `kind` is QUESTION_AMBIGUOUS (the head `head` is in AMBIGUOUS and its question is the table's),
    QUESTION_INDISTINGUISHABLE (the model cannot tell `head` from other instruments), QUESTION_UNHEARD (the model
    hears neither `head` nor its family on that sound, but something else) or QUESTION_TEXT (a stored
    sentence that was not recognized: shown as is in `text`). `mixed_with` are the heads of other families that
    detected the same sound."""

    kind: str
    head: str = ""
    mixed_with: tuple[str, ...] = ()
    text: str = ""

    def to_dict(self) -> dict:
        if self.kind == QUESTION_TEXT:
            return {"type": self.kind, "text": self.text}
        return {"type": self.kind, "head": self.head, "mixed_with": list(self.mixed_with)}


def parse_question(raw: dict | None) -> DoubtQuestion | None:
    """The question of a curation.json, as data. None without a question."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"question with an unknown format {raw!r}")
    kind = raw["type"]
    if kind == QUESTION_TEXT:
        return DoubtQuestion(kind, text=str(raw["text"]))
    if kind not in (QUESTION_AMBIGUOUS, QUESTION_INDISTINGUISHABLE, QUESTION_UNHEARD):
        raise ValueError(f"unknown question type {kind!r}")
    return DoubtQuestion(kind, str(raw["head"]), tuple(str(head) for head in raw.get("mixed_with") or ()))


def assess_doubt(members: list[str], name_key: str, heads: dict[str, Head],
                 evidence: HeadEvidence | None = None) -> dict | None:
    """Asks the user when the head is ambiguous or the group mixes instruments of different families. The question is
    a DoubtQuestion; the candidates and the stored name are catalog names. With the classifier's evidence, a member it
    outvotes does not make the group mixed, and the instruments it hears there are candidates too (the most likely
    first, after the head's own)."""
    name_head = heads[name_key].head
    outvoted = outvoted_heads(members, heads, evidence)
    others = [heads[key].head for key in members if key != name_key and key not in outvoted]
    mixed = [head for head in others if not is_related(head, name_head)
             and TAXONOMY[head].group != TAXONOMY[name_head].group and not TAXONOMY[head].is_family]
    asked_head = name_head
    if evidence is not None and evidence.rejects(members, name_head):
        # Never named after an instrument the classifier does not hear: asked at its family's level.
        asked_head = next(iter(ancestors(name_head)), None) or evidence.top_family(members) or name_head
    is_unheard = evidence is not None and evidence.is_unheard(members, asked_head)
    if is_unheard and asked_head not in AMBIGUOUS:
        # The classifier hears neither the head nor its family: never named silently after it. A member that has its
        # own question (the accordion head of a Keyboards cluster) puts it, and otherwise the sound is asked with the
        # instruments the classifier hears.
        asked_head = next((heads[key].head for key in members if heads[key].head in AMBIGUOUS), asked_head)
    ambiguity = AMBIGUOUS.get(asked_head)
    if ambiguity is None and not mixed and asked_head == name_head and not is_unheard:
        return None
    mixed = list(dict.fromkeys(mixed))
    if ambiguity:
        candidates = list(ambiguity["candidates"])
        kind, name = QUESTION_AMBIGUOUS, ambiguity["name"]
    else:
        candidates = [TAXONOMY[asked_head].name]
        kind = QUESTION_UNHEARD if is_unheard else QUESTION_INDISTINGUISHABLE
        name = f"{TAXONOMY[asked_head].name} (doubtful)"
    if evidence is None:
        heard = []
    else:
        listened = evidence.closest(members) if is_unheard else evidence.candidates(members)
        heard = [head for head in listened if head != asked_head and head not in ancestors(asked_head)]
    for head in [*mixed, *heard]:
        label = TAXONOMY[head].name
        if label not in candidates:
            candidates.append(label)
    return {"name": name, "head": asked_head, "question": DoubtQuestion(kind, asked_head, tuple(mixed)),
            "candidates": candidates, "mixed_with": mixed}


# ---------------------------------------------------------------- subdivision

def explained_ratio(parent: np.ndarray, children: list[np.ndarray]) -> float:
    """Share of the parent's energy the sum of the children covers (1 minus the positive residual)."""
    frames = min(len(parent), *(len(child) for child in children))
    parent = parent[:frames]
    covered = sum(child[:frames] for child in children)
    return float(1 - np.maximum(parent - covered, 0).sum() / parent.sum())


def energy_share(parent: np.ndarray, child: np.ndarray) -> float:
    frames = min(len(parent), len(child))
    return float(child[:frames].sum() / parent[:frames].sum())


def containment(weak: np.ndarray, strong: np.ndarray) -> float:
    """Share of the weak head's energy that falls in cells (time, band) where the strong one sounds as loud or louder.

    It is asymmetric: a leak (shadow) of X lies almost entirely inside X, but X does not lie inside it.
    """
    frames = min(len(weak), len(strong))
    return float(np.minimum(weak[:frames], strong[:frames]).sum() / weak[:frames].sum())


# Containment from which a head the classifier does not hear (`HeadEvidence.rejects`) is a leak of a louder head: the
# usual one (`Thresholds.shadow_containment`) guards a real instrument that shares much of its sound with a louder one;
# when the classifier hears no such instrument, most of its energy inside the louder head is enough.
REJECTED_SHADOW_CONTAINMENT = 0.8


def find_shadow(key: str, heads: dict[str, Head], thresholds: Thresholds,
                related: Callable[[str, str], bool] | None = None,
                evidence: HeadEvidence | None = None) -> dict | None:
    """The louder head of the same stem, with no taxonomic kinship, this one is a leak of; None if there is none.
    `related` says which heads are kin (the taxonomy by default; the SW tracks are only kin of themselves). With the
    classifier's evidence, a head it names as its own instrument (or its family) is never the leak of a louder head
    whose own audio it hears as this one's instrument rather than that head's (a flute named Woodwinds is no leak of
    a harmonica head that sounds like a flute); and a head whose instrument it does not hear at all
    (`HeadEvidence.rejects`) is a leak from REJECTED_SHADOW_CONTAINMENT."""
    related = related or is_related
    weak = heads[key]
    minimum = thresholds.shadow_containment
    if evidence is not None and evidence.rejects([key], weak.head):
        minimum = min(minimum, REJECTED_SHADOW_CONTAINMENT)
    best = None
    for other_key, other in heads.items():
        gap = other.level_db - weak.level_db
        if other.stem != weak.stem or gap < thresholds.shadow_gap_db or related(weak.head, other.head):
            continue
        if (evidence is not None and evidence.names_as(key, weak.head)
                and evidence.prefers([other_key], weak.head, other.head)):
            continue
        value = containment(weak.band, other.band)
        if value >= minimum and (best is None or value > best["containment"]):
            best = {"of": other_key, "containment": value, "gap_db": gap,
                    "similarity": band_similarity(weak.band, other.band)}
    return best


def covered_heads(kept_levels: dict[str, float]) -> dict[str, dict]:
    """Heads that a SW track the curation kept already covers: head -> {stem, level_db}. `kept_levels` are the kept
    SW tracks with their level relative to the mix."""
    return {head: {"stem": stem, "level_db": level}
            for stem, level in kept_levels.items()
            for head in SEPARATED_COVERS.get(stem, [])}


def is_covered(head: Head, covered: dict[str, dict]) -> bool:
    """A head of "other" that a kept SW track already covers (`covered_heads`): it only decides what folds into that
    track and never becomes a track of its own."""
    return head.stem == OTHERS_STEM and head.head in covered


def is_same_track(first: str, second: str) -> bool:
    """Kinship of the SW tracks: each one is a different instrument, so a track is only kin of itself."""
    return first == second


def curate_stems(heads: dict[str, Head], thresholds: Thresholds, leak_ceiling_db: float) -> list[dict]:
    """The SW tracks that go to Discarded, with the rules of the Mega heads on their own scale (`thresholds`, from
    stem_curation.stem_thresholds_for): empty (level or activity below the thresholds, relative to the mix) or, below
    `leak_ceiling_db`, a leak of a louder track. `heads` are the SW tracks as heads of the "mix" pass. There is no
    fusion by similarity nor families: the 6 tracks are always different instruments."""
    discarded = []
    candidates = {}
    for key, head in heads.items():
        reason = empty_reason(head, thresholds)
        if reason:
            discarded.append({"key": key, "head": head.head, "stem": head.stem, "kind": "empty", "reason": reason,
                              "level_db": head.level_db})
        elif head.band is not None:
            candidates[key] = head
    for key, head in candidates.items():
        if head.level_db >= leak_ceiling_db:
            continue
        shadow = find_shadow(key, candidates, thresholds, is_same_track)
        if shadow:
            discarded.append({"key": key, "head": head.head, "stem": head.stem, "kind": "leak",
                              "level_db": head.level_db, "of": shadow["of"],
                              "reason": f"leak of {candidates[shadow['of']].head}: containment "
                                        f"{shadow['containment']:.2f}, {shadow['gap_db']:.1f} dB lower",
                              **{name: shadow[name] for name in ("containment", "gap_db", "similarity")}})
    return discarded


@dataclass
class Cluster:
    members: list[str]
    name_key: str
    family_key: str | None = None
    aliases: list[dict] = field(default_factory=list)


def propose_subdivision(family: Head, family_band: np.ndarray, candidates: list[tuple[str, np.ndarray]],
                        thresholds: Thresholds) -> dict:
    """Measures how a family divides into its children.

    `candidates` are (key, band) of the child groups, disjoint from each other. Those that carry at least
    child_min_share of the family's energy are significant; the rest are minor. `explained` is the share of the family
    the significant ones cover together. Whether the family shows as a group of them is decided when the curation is
    read (`zapada.separation.grouping`), against the threshold the person chose, so this only measures.
    """
    shares = {key: energy_share(family_band, band) for key, band in candidates}
    significant = [(key, band) for key, band in candidates if shares[key] >= thresholds.child_min_share]
    minor = [key for key, _ in candidates if shares[key] < thresholds.child_min_share]
    explained = explained_ratio(family_band, [band for _, band in significant]) if significant else 0.0
    return {
        "significant": [key for key, _ in significant],
        "minor": minor,
        "shares": shares,
        "explained": explained,
    }


# ---------------------------------------------------------------- curado completo

def track_dict(cluster: Cluster, heads: dict[str, Head], doubt: dict | None) -> dict:
    """A node of the unit tree for a cluster: its key is the head that names it, and its head too, unless the doubt
    asks it at another head's level (an instrument the classifier does not hear is asked as its family)."""
    head = heads[cluster.name_key]
    named_head = doubt["head"] if doubt else head.head
    entry = TAXONOMY[named_head]
    return {
        "key": cluster.name_key,
        "head": named_head,
        "stem": head.stem,
        "name": doubt["name"] if doubt else entry.name,
        "catalog": entry.catalog,
        "family": entry.family,
        "family_name": FAMILY_NAMES[entry.family],
        "level_db": head.level_db,
        "active_seconds": head.active_seconds,
        "active_pct": head.active_pct,
        "doubtful": doubt is not None,
        "question": doubt["question"].to_dict() if doubt else None,
        "candidates": doubt["candidates"] if doubt else [],
        "aliases": cluster.aliases,
    }


def build_aliases(members: list[str], name_key: str, heads: dict[str, Head], matrix: SimilarityMatrix) -> list[dict]:
    return [
        {"key": key, "head": heads[key].head, "stem": heads[key].stem, "name": TAXONOMY[heads[key].head].name,
         "similarity": pair_similarity(matrix, name_key, key), "level_db": heads[key].level_db}
        for key in members if key != name_key
    ]


def iterate_tracks(units: list[dict]) -> Iterator[dict]:
    """Every node of the unit tree, each one before its children."""
    for unit in units:
        yield unit
        yield from iterate_tracks(unit.get("children", []))


def fold_dict(members: list[str], twins: list[str], pool: dict[str, Head], matrix: SimilarityMatrix,
              covered: dict[str, dict]) -> dict:
    """Content of "other" that belongs to an instrument with its own stem: it is added to that stem.

    Aliases (heads with the same sound, such as guitar and electric-guitar) are added only once: the loudest covered
    head is chosen and the others are recorded as aliases.
    """
    representative = max(twins, key=lambda key: pool[key].level_db)
    head = pool[representative]
    stem = covered[head.head]["stem"]
    return {"key": representative, "head": head.head, "stem": head.stem, "target": stem,
            "sw_level_db": covered[head.head]["level_db"], "level_db": head.level_db,
            "active_seconds": head.active_seconds, "active_pct": head.active_pct,
            "aliases": build_aliases(members, representative, pool, matrix)}


def discarded_head(key: str, head: Head, kind: str, reason: str, **details: object) -> dict:
    """A discarded head as curation.json keeps it: its key, head, stem, level, kind and the reason shown."""
    return {"key": key, "head": head.head, "stem": head.stem, "kind": kind, "reason": reason,
            "level_db": head.level_db, **details}


def curate(heads: dict[str, Head], thresholds: Thresholds = Thresholds(),
           covered: dict[str, dict] | None = None, evidence: HeadEvidence | None = None) -> dict:
    """The tree of units (a track, or a family with its children, nested by the taxonomy: Strings > Bowed strings >
    Violin), the discarded heads with their reason and the content to fold into the SW stems.

    `covered` are the heads that an audible SW stem already covers. The ones of "other" that are not empty are not
    shown as a new track: they are folded into that stem (folds), once per group of aliases. `evidence` is what the
    track classifier heard in the heads (`head_evidence`): with it, the choice among heads that hold the same sound
    (a leak and its louder head, the members of a cluster, a family and its only child) follows what it hears.
    """
    discarded: list[dict] = []
    kept, references = split_empty_heads(heads, covered or {}, thresholds, discarded)
    kept = drop_leaks(kept, thresholds, discarded, evidence)
    pool = {**kept, **references}
    order = sorted(pool, key=lambda key: -pool[key].level_db)
    matrix = similarity_matrix(order, {key: pool[key].band for key in order})
    clusters, folds = group_heads(order, pool, kept, references, matrix, covered or {}, thresholds, evidence)
    units = build_units(clusters, kept, matrix, discarded, thresholds, evidence)
    discard_redundant_aliases(units, discarded)
    mark_same_instrument(units)
    units.sort(key=lambda unit: -unit["level_db"])
    return {"units": units, "discarded": first_of_each_key(discarded), "folds": folds,
            "thresholds": thresholds.__dict__}


def first_of_each_key(discarded: list[dict]) -> list[dict]:
    """The discarded heads with each key once, with the first reason given (a head minor inside its family and also an
    alias of it is listed as minor)."""
    seen: set[str] = set()
    unique = []
    for entry in discarded:
        if entry["key"] not in seen:
            seen.add(entry["key"])
            unique.append(entry)
    return unique


def split_empty_heads(heads: dict[str, Head], covered: dict[str, dict], thresholds: Thresholds,
                      discarded: list[dict]) -> tuple[dict[str, Head], dict[str, Head]]:
    """Discards the empty heads and splits the rest into the kept ones and the references: heads of "other" that a SW
    stem already covers, which only decide what is folded into it."""
    kept: dict[str, Head] = {}
    references: dict[str, Head] = {}
    for key, head in heads.items():
        reason = empty_reason(head, thresholds)
        if reason:
            discarded.append(discarded_head(key, head, "empty", reason))
        elif is_covered(head, covered):
            references[key] = head
        else:
            kept[key] = head
    return kept, references


def drop_leaks(kept: dict[str, Head], thresholds: Thresholds, discarded: list[dict],
               evidence: HeadEvidence | None = None) -> dict[str, Head]:
    """Discards each kept head that is a leak (shadow) of a louder unrelated head of its stem; every head is judged
    against all the kept ones, leaks included."""
    leaks = set()
    for key, head in kept.items():
        shadow = find_shadow(key, kept, thresholds, evidence=evidence)
        if shadow:
            leaks.add(key)
            reason = (f"leak of {TAXONOMY[kept[shadow['of']].head].name}: containment "
                      f"{shadow['containment']:.2f}, {shadow['gap_db']:.1f} dB lower, similarity "
                      f"{shadow['similarity']:.2f}")
            discarded.append(discarded_head(key, head, "leak", reason, of=shadow["of"],
                                            **{name: shadow[name] for name in ("containment", "gap_db", "similarity")}))
    return {key: head for key, head in kept.items() if key not in leaks}


def group_heads(order: list[str], pool: dict[str, Head], kept: dict[str, Head], references: dict[str, Head],
                matrix: SimilarityMatrix, covered: dict[str, dict], thresholds: Thresholds,
                evidence: HeadEvidence | None = None) -> tuple[list[Cluster], list[dict]]:
    """Groups the heads of each stem by similarity: a group with a covered head is folded into its SW stem, any other
    becomes a cluster named by its most specific head (`name_cluster`). With the classifier's evidence, the family of
    a cluster is one its name belongs to, and not one the classifier outvotes: an accordion head that sounds the same
    as the Keyboards head is an accordion, not a keyboard."""
    clusters, folds = [], []
    stems = sorted({pool[key].stem for key in order})
    groups = [members for stem in stems
              for members in cluster_by_similarity([key for key in order if pool[key].stem == stem], matrix,
                                                   thresholds.cluster_similarity)]
    for members in groups:
        twins = [key for key in members if key in references]
        if twins:
            folds.append(fold_dict(members, twins, pool, matrix, covered))
            continue
        name_key = name_cluster(members, kept, matrix, evidence)
        families = [key for key in members if TAXONOMY[kept[key].head].is_family]
        if evidence is not None:
            outvoted = outvoted_heads(members, kept, evidence)
            name_head = kept[name_key].head
            families = [key for key in families if key not in outvoted
                        and (key == name_key or is_descendant(name_head, kept[key].head))]
        # Winds sounding the same as Brass (or Woodwinds) is that family: it never stands for both.
        families = [key for key in families if kept[key].head not in SPLIT_FAMILY_HEADS] or families
        family_key = max(families, key=lambda key: kept[key].level_db) if families else None
        clusters.append(Cluster(members, name_key, family_key, build_aliases(members, name_key, kept, matrix)))
    return clusters, folds


def build_units(clusters: list[Cluster], kept: dict[str, Head], matrix: SimilarityMatrix, discarded: list[dict],
                thresholds: Thresholds, evidence: HeadEvidence | None = None) -> list[dict]:
    """One unit per cluster, the broadest families first: a family takes the clusters of its descendants as its
    children, nested by the taxonomy (`family_unit`)."""
    units: list[dict] = []
    absorbed: set[int] = set()
    unrooted_depth = 99
    for cluster in sorted(clusters, key=lambda each: depth(kept[each.family_key].head) if each.family_key
                          else unrooted_depth):
        if id(cluster) in absorbed:
            continue
        absorbed.add(id(cluster))
        if cluster.family_key is None:
            units.append(leaf_unit(track_dict(cluster, kept, assess_doubt(cluster.members, cluster.name_key, kept,
                                                                          evidence))))
        else:
            units.append(family_unit(cluster, clusters, absorbed, kept, matrix, discarded, thresholds, evidence))
    return units


def discard_redundant_aliases(units: list[dict], discarded: list[dict]) -> None:
    """An alias of a shown track that is not shown itself goes to the discarded heads as redundant."""
    shown = {track["key"] for track in iterate_tracks(units)}
    for track in iterate_tracks(units):
        for alias in track["aliases"]:
            if alias["key"] not in shown:
                shown.add(alias["key"])
                discarded.append({"key": alias["key"], "head": alias["head"], "stem": alias["stem"],
                                  "kind": "redundant",
                                  "reason": f"redundant with {track['name']} at similarity {alias['similarity']:.2f}",
                                  "into": track["key"], "similarity": alias["similarity"],
                                  "level_db": alias["level_db"]})


def mark_same_instrument(units: list[dict]) -> None:
    """The same instrument in different stems (the bass in the bass track and its remainder in Other) is not merged by
    similarity; it is flagged."""
    tracks = list(iterate_tracks(units))
    for track in tracks:
        track["also_in"] = sorted({other["stem"] for other in tracks
                                   if other["head"] == track["head"] and other["stem"] != track["stem"]})


def leaf_unit(track: dict) -> dict:
    """A unit that is one track: no children."""
    return {**track, "kind": UNIT_TRACK, "group_kind": None, "children": []}


def taxonomy_position(cluster: Cluster, kept: dict[str, Head]) -> str:
    """The head that places a cluster in the taxonomy: its family head if it has one, otherwise its name."""
    return kept[cluster.family_key or cluster.name_key].head


def direct_descendants(family_head: str, candidates: list[Cluster], kept: dict[str, Head]) -> list[Cluster]:
    """The candidates that hang right under `family_head`: no other candidate family lies between them and it (Brass
    lies between Winds and Trumpet, so Trumpet goes under Brass, not beside it)."""
    positions = {id(cluster): taxonomy_position(cluster, kept) for cluster in candidates}
    families = {positions[id(cluster)] for cluster in candidates if cluster.family_key is not None}
    return [cluster for cluster in candidates
            if not any(is_descendant(positions[id(cluster)], other) and other != positions[id(cluster)]
                       and is_descendant(other, family_head) for other in families)]


def family_unit(cluster: Cluster, pool: list[Cluster], absorbed: set[int], kept: dict[str, Head],
                matrix: SimilarityMatrix, discarded: list[dict], thresholds: Thresholds,
                evidence: HeadEvidence | None = None) -> dict:
    """The unit of a cluster with a family head, nested and disjoint (docs/formats.md, "Curation"): its children are
    the clusters of its descendants in `pool` that hang right under it, each built the same way one level down
    (Strings > Bowed strings > Violin), plus the cluster's own specific head when it has one. Children carrying too
    little of the family's energy go to Discarded as `minor` and stay inside it. With 2 or more significant children
    the unit is a group (`kind` "group") with the measure of how much of the family they explain; with a single one,
    that child takes the family's place (the family head goes to Discarded as redundant, or is its
    `alternative_family` when the child is the cluster's own specific head); with none, the family is one track. A
    family of SPLIT_FAMILY_HEADS (Winds) keeps every child, however few and however little of it they carry, as a
    group even with one child: the reading replaces it by them or keeps it as one track (`curated_tracks`).

    With the classifier's evidence, an instrument child that it hears, on the child's own audio, as another
    instrument of this family is no child (`redundant` into the family: a saxophone head that sounds like the flute's
    leak), and the family takes its only child's place only if it hears that child as the family's first instrument
    on the family's audio; otherwise the family stays one track named by the family, its only child redundant into
    it (a Keyboards head is not a harpsichord because a harpsichord head lies inside it)."""
    family = kept[cluster.family_key]
    family_name = TAXONOMY[family.head].name
    is_self_specific = not TAXONOMY[kept[cluster.name_key].head].is_family
    family_cluster = Cluster(cluster.members, cluster.family_key, cluster.family_key,
                             build_aliases(cluster.members, cluster.family_key, kept, matrix))
    family_track = track_dict(family_cluster, kept, assess_doubt(cluster.members, cluster.family_key, kept, evidence))
    own_specific = Cluster(cluster.members, cluster.name_key, None, cluster.aliases) if is_self_specific else None
    local_pool = [*pool, *((own_specific,) if own_specific is not None else ())]
    descendants = [other for other in local_pool if other is not cluster and id(other) not in absorbed
                   and kept[other.name_key].stem == family.stem
                   and is_descendant(taxonomy_position(other, kept), family.head)]
    direct = direct_descendants(family.head, descendants, kept)
    for child in direct:
        absorbed.add(id(child))
    if evidence is not None:
        heard_elsewhere = {id(child) for child in direct if child.family_key is None and child is not own_specific
                           and (evidence.names_apart(child.name_key, (kept[child.name_key].head, family.head))
                                or evidence.rejects(child.members, kept[child.name_key].head))}
        discarded.extend(discarded_head(key, kept[key], "redundant", f"heard as no instrument of {family_name}",
                                        into=cluster.family_key)
                         for child in direct if id(child) in heard_elsewhere for key in child.members)
        direct = [child for child in direct if id(child) not in heard_elsewhere]
    if not direct:
        return leaf_unit(family_track)
    nodes = []
    for child in direct:
        if child.family_key is not None:
            nodes.append(family_unit(child, local_pool, absorbed, kept, matrix, discarded, thresholds, evidence))
        else:
            nodes.append(leaf_unit(track_dict(child, kept, assess_doubt(child.members, child.name_key, kept,
                                                                        evidence))))
    by_key = {node["key"]: node for node in nodes}
    verdict = propose_subdivision(family, family.band, [(key, kept[key].band) for key in by_key], thresholds)
    is_split_family = family.head in SPLIT_FAMILY_HEADS
    for key in () if is_split_family else verdict["minor"]:
        reason = f"contributes only {verdict['shares'][key] * 100:.1f}% of the energy of {family_name}"
        discarded.append(discarded_head(key, kept[key], "minor", reason))
    # A family of SPLIT_FAMILY_HEADS keeps every child that is not empty, however few: the reading decides.
    children = nodes if is_split_family else [by_key[key] for key in verdict["significant"]]
    subdivision = {"family": family_name, "explained": verdict["explained"], "shares": verdict["shares"]}
    if not children:
        return leaf_unit(family_track)
    if len(children) > 1 or is_split_family:
        return {**family_track, "kind": UNIT_GROUP, "group_kind": GROUP_FAMILY, "children": children,
                "subdivision": subdivision}
    (only,) = children
    if own_specific is not None and only["key"] == cluster.name_key:
        return {**only, "alternative_family": family_name, "subdivision": subdivision}
    if evidence is not None and not evidence.is_first_of_family(cluster.members, only["head"], family.head):
        discarded.extend(discarded_head(node["key"], kept[node["key"]], "redundant",
                                        f"heard as another instrument of {family_name}", into=cluster.family_key)
                         for node in iterate_tracks([only]))
        discarded.extend(discarded_head(alias["key"], kept[alias["key"]], "redundant", f"redundant with {family_name}",
                                        into=cluster.family_key)
                         for node in iterate_tracks([only]) for alias in node["aliases"])
        return leaf_unit(family_track)
    discarded.extend(discarded_head(key, kept[key], "redundant", f"holds only {only['name']}", into=only["key"])
                     for key in [cluster.family_key, *(alias["key"] for alias in family_track["aliases"])])
    return only


def signal_level_db(signal: np.ndarray) -> float:
    """RMS level of a signal (all samples and channels) in dBFS; SILENCE_DBFS if it is fully silent."""
    energy = float(np.mean(np.square(signal, dtype=np.float64)))
    return round(10 * math.log10(energy), 2) if energy > 0 else SILENCE_DBFS


def fold_into(base: np.ndarray, added: list[np.ndarray]) -> tuple[np.ndarray, dict]:
    """Adds the folded heads to a SW track; signals shaped (samples, channels).

    Returns the summed track, ready to write, and its levels: `before_db` and `after_db` are the track's level before
    and after the sum, `delta_db` the added gain the app shows (what "other" brings) and `gain_db` the cut applied
    afterwards to the whole track so it does not clip (0 if none was needed). The cut is not part of `delta_db`: it is
    volume of the written track, not content."""
    summed = base.copy()
    for signal in added:
        length = min(len(summed), len(signal))
        summed[:length] += signal[:length]
    before_db, after_db = signal_level_db(base), signal_level_db(summed)
    peak = float(np.abs(summed).max()) if summed.size else 0.0
    gain_db = round(20 * math.log10(FOLD_CEILING / peak), 2) if peak > FOLD_CEILING else 0.0
    if gain_db:
        summed *= np.float32(10 ** (gain_db / 20))
    return summed, {"before_db": before_db, "after_db": after_db, "delta_db": round(after_db - before_db, 2),
                    "gain_db": gain_db}
