"""What our track instrument classifier heard in the Mega heads, as evidence for the curation's choices among heads
that hold the same sound (docs/app.md, "Instrument separation and solo instrument", choosing among overlapping heads).

The Mega names its heads by the mask that produced them, and a mask often catches another instrument: on real mixes
its harmonica head holds a flute, an oboe or a clarinet more often than a harmonica, and a keyboard head can hold an
accordion. When two heads hold the same sound (one a leak of the other, both in one cluster, or a family and its only
child), the curation keeps one and names the unit after it; this module says which one the classifier hears.

The choices compare the heads at stake on the same audio, never a head against every class: the classifier is weak on
some classes (the viola, the harmonica and the accordion score low even when they sound, docs/app.md), so a low
score alone only keeps a unit from being named after that instrument (`rejects`: it is asked at its family's level)
and never removes audio from the tracks. Without Qt or torch: the scores come from `naming` in curation.json.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from zapada.separation.curation import TAXONOMY, is_descendant, is_related
from zapada.separation.track_classifier import CLASSES, INSTRUMENTS, MIN_PRESENCE, targets_of

# An instrument the classifier scores at least this on a doubtful unit's audio is offered as a candidate of its
# question, up to MAX_CANDIDATES of them, the most likely first.
CANDIDATE_MIN_SCORE = 0.1
MAX_CANDIDATES = 3
# An instrument the classifier scores under this on a head's audio, while an instrument sounds there, is not what
# sounds: no unit is named after it. Measured on 189 Mega heads of 40 band mixes of sound sources the classifier never
# heard and of the URMP pieces, whose head named the instrument that sounded: 14 (7 %) score under it, 10 of them
# violas and harmonicas, the classes it barely knows; the unit is then asked at the level of its family instead.
REJECT_SCORE = 0.02
# A head whose own classes (itself and its families) all score under UNHEARD_SUPPORT on its audio, while a class that
# is no kin of it scores at least RIVAL_SCORE there, is not what sounds, and its family is not either: the classifier
# hears something else (a bandoneon head named Keyboards: keys 0.045, bowed strings 0.41, violin 0.25). The unit is
# asked instead of named after the head. Measured on the 17 heads with classifier scores of a real band work: 4 fall
# under the rule (the Keyboards and Accordion heads that held a bandoneon, and a bass and a harmonica head, which the
# SW tracks cover and never become units); the 13 others, among them a cello at 0.088 with no rival, do not.
UNHEARD_SUPPORT = 0.1
RIVAL_SCORE = 0.25
# The instruments offered by a question of a head the classifier does not hear: the closest ones by score, none under
# the noise floor.
CLOSEST_MIN_SCORE = REJECT_SCORE

Scores = dict[str, float]


@dataclass(frozen=True)
class HeadEvidence:
    """The classifier's scores of every head it heard with an instrument sounding (`presence` at least MIN_PRESENCE),
    by head key."""

    scores: dict[str, Scores]
    names: dict[str, str]

    @classmethod
    def from_naming(cls, naming: dict | None) -> HeadEvidence:
        """The evidence in the `naming` part of curation.json. A head with no window that sounds, with too little
        presence or scored by an older model (without every class of this one) gives none."""
        heard, names = {}, {}
        for key, track in ((naming or {}).get("tracks") or {}).items():
            scores = track.get("scores") or {}
            if (int(track.get("windows", 0)) > 0 and float(track.get("presence", 0.0)) >= MIN_PRESENCE
                    and all(name in scores for name in CLASSES)):
                heard[str(key)] = {name: float(scores[name]) for name in CLASSES}
                name = (track.get("name") or {}).get("head")
                if name in CLASSES:
                    names[str(key)] = str(name)
        return cls(heard, names)

    def heard(self, keys: Iterable[str]) -> Scores | None:
        """The mean scores of the heads of `keys` the classifier heard (several heads of one sound are several views
        of it); None if it heard none of them."""
        judged = [self.scores[key] for key in keys if key in self.scores]
        if not judged:
            return None
        return {name: sum(scores[name] for scores in judged) / len(judged) for name in CLASSES}

    def prefers(self, keys: Iterable[str], rival: str, head: str) -> bool:
        """Whether, on the audio of `keys`, the classifier hears the head `rival` rather than `head` (two heads of
        the taxonomy that are not kin): the best score of the classes only `rival` is (itself and its families) beats
        the best of those only `head` is. The classes both are (Winds, for a trumpet and a saxophone) do not count.
        False when it heard nothing there or either head is no class at all (a sitar, Strings)."""
        scores = self.heard(keys)
        if scores is None:
            return False
        rival_support = distinct_support(scores, rival, head)
        own_support = distinct_support(scores, head, rival)
        return rival_support is not None and own_support is not None and rival_support > own_support

    def is_first_of_family(self, keys: Iterable[str], head: str, family: str) -> bool:
        """Whether, on the audio of `keys`, no other instrument of `family` scores above `head` (the classifier hears
        it as that family's instrument). True when it cannot judge: no scores there, or `head` is no class."""
        scores = self.heard(keys)
        if scores is None or head not in INSTRUMENTS:
            return True
        return all(scores[name] <= scores[head] for name in INSTRUMENTS
                   if name != head and is_descendant(name, family))

    def names_apart(self, key: str, heads: Iterable[str]) -> bool:
        """Whether the classifier names the audio of the head `key` (a name it gives only when sure,
        `track_classifier.name_track`) as something that is no kin of any of `heads` (a saxophone head of the
        Woodwinds named Bowed strings)."""
        name = self.names.get(key)
        return name is not None and not any(is_related(name, head) for head in heads)

    def names_as(self, key: str, head: str) -> bool:
        """Whether the classifier names the audio of the head `key` (only when sure) as `head` itself, an instrument
        of it or its own family (a flute head named Woodwinds); a broader family (Winds, which is brass too) does not
        tell one wind from another."""
        name = self.names.get(key)
        return name is not None and (name == head or is_descendant(name, head) or name == TAXONOMY[head].parent)

    def rejects(self, keys: Iterable[str], head: str) -> bool:
        """Whether, on the audio of `keys`, the classifier scores the instrument `head` under REJECT_SCORE (False if
        it heard nothing there or `head` is no instrument it knows)."""
        scores = self.heard(keys)
        return scores is not None and head in INSTRUMENTS and scores[head] < REJECT_SCORE

    def is_unheard(self, keys: Iterable[str], head: str) -> bool:
        """Whether, on the audio of `keys`, the classifier hears neither `head` nor any family of it (every class it
        is scores under UNHEARD_SUPPORT) and hears another class that is no kin of it (RIVAL_SCORE or more). False
        when it heard nothing there or `head` is no class at all (a sitar, Strings)."""
        scores = self.heard(keys)
        own = targets_of(head)
        if scores is None or not own:
            return False
        rival = max((scores[name] for name in CLASSES if name not in own and not is_related(name, head)), default=0.0)
        return max(scores[name] for name in own) < UNHEARD_SUPPORT and rival >= RIVAL_SCORE

    def closest(self, keys: Iterable[str]) -> list[str]:
        """The instruments (heads of the taxonomy) the classifier scores highest on the audio of `keys`, the most
        likely first: up to MAX_CANDIDATES of those scoring at least CLOSEST_MIN_SCORE."""
        scores = self.heard(keys)
        if scores is None:
            return []
        ranked = sorted((name for name in INSTRUMENTS if scores[name] >= CLOSEST_MIN_SCORE),
                        key=lambda name: -scores[name])
        return ranked[:MAX_CANDIDATES]

    def top_family(self, keys: Iterable[str]) -> str | None:
        """The family (a family head of the taxonomy that is a class) the classifier scores highest on the audio of
        `keys`, the narrowest on a tie; None if it heard nothing there."""
        scores = self.heard(keys)
        if scores is None:
            return None
        families = [name for name in CLASSES if TAXONOMY[name].is_family]
        return max(families, key=lambda name: (scores[name], len(targets_of(name))))

    def candidates(self, keys: Iterable[str]) -> list[str]:
        """The instruments (heads of the taxonomy) the classifier hears on the audio of `keys`, the most likely first:
        those scoring at least CANDIDATE_MIN_SCORE, up to MAX_CANDIDATES."""
        scores = self.heard(keys)
        if scores is None:
            return []
        ranked = sorted((name for name in INSTRUMENTS if scores[name] >= CANDIDATE_MIN_SCORE),
                        key=lambda name: -scores[name])
        return ranked[:MAX_CANDIDATES]


def distinct_support(scores: Scores, head: str, other: str) -> float | None:
    """The best score among the classes `head` is (`targets_of`: itself and its families) that `other` is not; None
    if there is none (the head is no class, or every class it is, `other` is too)."""
    shared = set(targets_of(other)) if other in TAXONOMY else set()
    values = [scores[name] for name in targets_of(head) if name not in shared]
    return max(values) if values else None
