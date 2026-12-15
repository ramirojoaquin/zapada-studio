"""Suggested names for the separated tracks, from what our track instrument classifier hears
(`zapada.separation.track_classifier`).

`separate-others` judges every saved head of the Mega right after separating it and keeps, per head, the scores and
the name the classifier gives (the `naming` part of curation.json, docs/formats.md); here is the rule that turns that
name into a suggestion for a unit of the curation. It never renames anything: the Tracks panel asks the user
(docs/app.md, "Naming the tracks"). Without PyTorch or Qt: the engine (`engines/separation/track_names.py`) listens to
the audio and this module decides, so the rule is tested with fake names.

A unit is offered the classifier's name when it says more than the unit's head (an instrument where the head is a
family: Winds that sound like a saxophone) or something else (a "Clarinet" that sounds like a saxophone), never when
it only repeats the head or names a family the head is already in.
"""
from __future__ import annotations

from dataclasses import dataclass

from zapada.separation.curation import SPLIT_FAMILY_HEADS, TAXONOMY, ancestors, is_descendant


@dataclass(frozen=True)
class NameSuggestion:
    """What a track sounds like: a head of the taxonomy (an instrument or a family; its name and catalog entries are
    the head's) and the classifier's confidence."""

    head: str
    confidence: float

    def to_dict(self) -> dict:
        return {"head": self.head, "confidence": round(self.confidence, 3)}


def parse_suggestion(raw: dict | None) -> NameSuggestion | None:
    """The suggestion of a curation.json track (or the name of a `naming` track); None without one. A head the
    taxonomy does not know is an error (ValueError), like a doubt of an unknown kind."""
    if not raw:
        return None
    head = str(raw["head"])
    if head not in TAXONOMY:
        raise ValueError(f"suggestion of an unknown head {head!r}")
    return NameSuggestion(head, float(raw["confidence"]))


def suggest_name(unit_head: str, heard: NameSuggestion | None) -> NameSuggestion | None:
    """The name to offer a unit whose head is `unit_head`, given the name the classifier heard in it: None when it
    heard nothing it names, the same head, or a family the head already belongs to (it says less than the head)."""
    if heard is None or heard.head == unit_head or heard.head in ancestors(unit_head):
        return None
    return heard


def attach_suggestions(units: list[dict], naming: dict | None) -> None:
    """Sets (or removes) the `suggestion` of each node of the stored unit tree that is a whole track, from the name
    `naming` holds for its key: a leaf, or a family of SPLIT_FAMILY_HEADS (Winds), which is one track when its children
    do not tell brass from woodwind apart (and is not a track at all when they do, so its suggestion is never read).
    A doubtful node is asked its question instead. A `naming` of an older build (scores without a name) suggests
    nothing."""
    tracks = (naming or {}).get("tracks", {})
    for unit in units:
        unit.pop("suggestion", None)
        attach_suggestions(unit.get("children", []), naming)
        if (unit.get("children") and unit["head"] not in SPLIT_FAMILY_HEADS) or unit.get("doubtful"):
            continue
        suggestion = suggest_name(unit["head"], parse_suggestion(tracks.get(unit["key"], {}).get("name")))
        if suggestion is not None:
            unit["suggestion"] = suggestion.to_dict()


def family_candidates(head: str, suggested: str | None = None) -> tuple[str, ...]:
    """The heads a track can be named, to choose another one, in the order of the taxonomy: the instruments under the
    narrowest family that holds both the track's head and the suggested one (Winds: flute, clarinet, oboe, bassoon,
    saxophone, trumpet, trombone, French horn, tuba; a Clarinet suggested as a saxophone: the woodwinds). Without such a
    family, the suggested head and the head itself, those that are instruments."""
    heads = (head, suggested) if suggested else (head,)
    chain = [head, *ancestors(head)] if TAXONOMY[head].is_family else ancestors(head)
    families = [family for family in chain if TAXONOMY[family].is_family
                and all(other == family or is_descendant(other, family) for other in heads)]
    if not families:
        return tuple(dict.fromkeys(name for name in (suggested, head) if name and not TAXONOMY[name].is_family))
    return tuple(name for name, entry in TAXONOMY.items()
                 if not entry.is_family and is_descendant(name, families[0]))
