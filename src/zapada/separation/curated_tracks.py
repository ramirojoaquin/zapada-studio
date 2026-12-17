"""Curated tracks for the mixer: what curate-stems (the 6 SW tracks) and separate-others (the heads of "others") left
in curation.json, with the user's decisions applied. No Qt. Contract in docs/formats.md
("Curation").

`read_curated_tracks` builds the units as a tree (a family with its instruments, nested by the taxonomy: Winds > Brass
> Trumpet), the folds into the SW tracks, the discarded ones (SW tracks and heads) and the drums question, without
curating again. Whether a family shows as its instruments follows the person's grouping settings and decisions
(`zapada.separation.grouping`); the units hang from the residue of "other" for the mixer (they sound by difference
with it), never from a track called Other.
`record_curation_decision` saves what the user decides from the Tracks panel in `user_decisions`, without touching
the rest of the file."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache
from pathlib import Path

from zapada.audio.mix_state import CuratedMix
from zapada.errors import CodedError
from zapada.files import file_lock, write_json_atomically
from zapada.formats import CURATION_VERSION, check_format, is_outdated_format
from zapada.separation.curation import (
    AMBIGUOUS,
    QUESTION_AMBIGUOUS,
    SPLIT_FAMILY_HEADS,
    TAXONOMY,
    DoubtQuestion,
    parse_question,
)
from zapada.separation.grouping import (
    ASK_ONCE,
    DEFAULT_GROUPING,
    JOIN_DECISION,
    SPLIT_DECISION,
    GroupingSettings,
    is_family_split,
    is_split_by_rule,
)
from zapada.separation.stem_curation import (
    DEFAULT_SENSITIVITY,
    DRUMS_CANDIDATES,
    DRUMS_DOUBT_NAME,
    QUESTION_DRUMS_KIND,
    QUESTION_STEM_HEARD_KIND,
    StemCuration,
    stem_curation_from_payload,
    stem_key,
    stem_of_key,
)
from zapada.separation.stem_naming import default_head, doubtful_head
from zapada.separation.stems import OTHERS_STEM, STEM_FORMAT
from zapada.separation.track_naming import NameSuggestion, parse_suggestion

LOGGER = logging.getLogger(__name__)

# Actions of user_decisions and the pair each one belongs to: per head, the last of each pair applies.
DECISION_PAIRS = {"recover": "membership", "remove": "membership", "unfold": "fold", "fold": "fold",
                  "answer": "answer", "confirm": "confirm", "decline": "suggestion", "split": "split", "join": "split"}
# Mega fields: a curation.json without "heads" only has the SW part (separate-others has not run yet).
MEGA_REQUIRED_FIELDS = ("heads", "units", "discarded", "folds")
# Kind of a discarded track the user removed (the others come from the curation: empty, leak, redundant, minor).
REMOVED_KIND = "removed"
# Winds and the families it stands for or that stand for it (`_read_top_units`): shown as redundant, never recovered.
REPLACED_KIND = "redundant"
# Root of the winds taxonomy: its family heads, alone, take the entry of their strongest head.
WIND_GROUP = "wind"
# Catalog entries a head without its own entry (or with variants) can be: the first is the suggested one.
HEAD_INSTRUMENTS = {
    "saxophone": ("alto-sax", "tenor-sax", "soprano-sax", "baritone-sax"),
    "trumpet": ("trumpet-bb", "trumpet-c", "flugelhorn"),
    "trombone": ("trombone-tenor", "bass-trombone"),
    "clarinet": ("clarinet-bb", "bass-clarinet"),
    "accordion": ("bandoneon", "button-accordion", "piano-accordion", "stradella-accordion"),
    "harmonica": ("diatonic-harmonica", "chromatic-harmonica-12", "chromatic-harmonica-16"),
    "synth": ("synthesizer",),
    "flute": ("flute", "piccolo"),
    "banjo": ("banjo-5-string",),
}


@dataclass(frozen=True)
class CuratedUnit:
    """A track found in "other": its key (the head, "other/saxophone"), visible name (stored English), suggested
    catalog entry and the ones it may be (none when the instrument is unknown), file (relative to the tracks folder),
    parent for the mixer (the residue `other` for a top-level unit, otherwise the family that contains it) and the
    state of its questions. A family keeps its instruments in `members` (each with its own members, nested by the
    taxonomy); they are its `children` (tracks of their own) only while it is split (`is_split`), otherwise the family
    is one track with their sum. `explained` is how much of the family its members explain (None without members);
    `is_split_by_rule` whether the threshold alone would split it and `split_decision` the person's `split` or
    `join`, if any. `suggestion` is the instrument (or narrower family) a whole track sounds like when the classifier
    hears more than or other than its name says, pending the person's answer (track_naming.py); a family with members
    never has one, it is offered the split instead."""

    key: str
    name: str
    head: str
    family: str
    file: str
    parent: str
    level_db: float
    instrument: str | None = None
    instruments: tuple[str, ...] = ()
    is_doubtful: bool = False
    suggestion: NameSuggestion | None = None
    question: DoubtQuestion | None = None
    candidates: tuple[str, ...] = ()
    is_confirmed: bool = False
    is_recovered: bool = False
    also_in: tuple[str, ...] = ()
    members: tuple[CuratedUnit, ...] = ()
    is_split: bool = False
    explained: float | None = None
    is_split_by_rule: bool = False
    split_decision: str | None = None
    answer: str | None = None
    answer_instrument: str | None = None

    @property
    def is_family(self) -> bool:
        return bool(self.members)

    @property
    def children(self) -> tuple[CuratedUnit, ...]:
        """The instruments of a family that are tracks of their own: its members once split, none while joined."""
        return self.members if self.is_split else ()

    def shown(self) -> tuple[CuratedUnit, ...]:
        """The unit and every unit under it that is a track or a group of the tree (the children of split families),
        each one before its children."""
        return (self, *(unit for child in self.children for unit in child.shown()))

    def family_units(self) -> tuple[CuratedUnit, ...]:
        """The unit and every family among its members at any depth, split or not."""
        nested = tuple(unit for member in self.members for unit in member.family_units())
        return ((self,) if self.is_family else ()) + nested


@dataclass(frozen=True)
class FoldedHead:
    """An Others head folded into an SW track; `is_folded` False if the user returned it to Others."""

    key: str
    name: str
    file: str
    is_folded: bool = True


@dataclass(frozen=True)
class CuratedFold:
    """What Others adds to an SW track: the summed gain (`delta_db`) and its heads."""

    target: str
    delta_db: float
    heads: tuple[FoldedHead, ...]


@dataclass(frozen=True)
class DiscardedHead:
    """A head that is not a track: the curation's kind and reason text (or the `removed` kind, without a reason, when
    the user took it out) and whether it can be recovered (only the ones that kept audio). A removed unit keeps the
    keys of the stored units that held it (`containers`, nearest first, ending in the residue "other"): its sound
    stays inside the nearest one that is still a track (`track_tree.holding_track`)."""

    key: str
    name: str
    kind: str
    reason: str
    level_db: float
    is_recoverable: bool
    containers: tuple[str, ...] = ()


@dataclass(frozen=True)
class CuratedTracks:
    """The units found in "other" as a tree, the folds, the discarded tracks (heads and SW tracks, the latter with key
    "mix/<track>"), the curation of the SW tracks (`stems`, None until curate-stems has run), the drums question
    (`drums_question`, if EfficientAT doubted and the user did not answer), the questions about first-pass tracks the
    classifier hears as another instrument than their name (`stem_questions`), the sensitivity it was curated with, the
    sections the user split into their lines (`split_sections`, the track of each one: "vocals", "other/trumpet") or
    joined again (`joined_sections`), the grouping settings it was read with and whether separate-others ran
    (`is_others_curated`)."""

    units: tuple[CuratedUnit, ...] = ()
    folds: tuple[CuratedFold, ...] = ()
    discarded: tuple[DiscardedHead, ...] = ()
    stems: StemCuration | None = None
    drums_question: CuratedUnit | None = None
    stem_questions: tuple[CuratedUnit, ...] = ()
    sensitivity: str = DEFAULT_SENSITIVITY
    split_sections: frozenset[str] = frozenset()
    joined_sections: frozenset[str] = frozenset()
    grouping: GroupingSettings = DEFAULT_GROUPING
    is_others_curated: bool = False

    def is_stem_kept(self, stem: str) -> bool:
        """The SW track is a mixer row (without SW curation, all of them are)."""
        return self.stems is None or self.stems.is_kept(stem)

    @property
    def is_percussion(self) -> bool:
        return self.stems is not None and self.stems.is_percussion

    def all_units(self) -> tuple[CuratedUnit, ...]:
        """All the units that are nodes of the tree, each family followed by its shown children, at any depth."""
        return tuple(unit for top in self.units for unit in top.shown())

    def unit(self, key: str) -> CuratedUnit | None:
        return next((unit for unit in self.all_units() if unit.key == key), None)

    def families(self) -> tuple[CuratedUnit, ...]:
        """The families with their instruments, split or joined, that are nodes of the tree."""
        return tuple(unit for unit in self.all_units() if unit.is_family)

    def split_question(self) -> tuple[CuratedUnit, ...]:
        """The families the threshold would split and the person has not decided on, while the mode is `ask-once`:
        the one question per work ("Split the groups into their instruments?"). Answering records a `split` or a
        `join` for each of them (`record_curation_decisions`). Empty in the other modes or once answered."""
        if self.grouping.split_mode != ASK_ONCE:
            return ()
        return tuple(unit for top in self.units for unit in top.family_units()
                     if unit.is_split_by_rule and unit.split_decision is None)

    def is_section_split(self, section: str) -> bool:
        """Whether the user split that section into its lines (a section stays as one track until then)."""
        return section in self.split_sections

    def section_decision(self, section: str) -> str | None:
        """The person's `split` or `join` on a section's lines, if any."""
        if section in self.split_sections:
            return SPLIT_DECISION
        return JOIN_DECISION if section in self.joined_sections else None

    def questions(self) -> tuple[CuratedUnit, ...]:
        """The questions the user has not answered yet: the drums one, those about first-pass tracks heard as another
        instrument, the doubtful units and the family tracks with a suggested name."""
        drums = (self.drums_question,) if self.drums_question is not None else ()
        others = (unit for unit in self.all_units() if unit.is_doubtful or unit.suggestion is not None)
        return (*drums, *self.stem_questions, *others)

    def fold_of(self, target: str) -> CuratedFold | None:
        return next((fold for fold in self.folds if fold.target == target), None)

    def mix(self) -> CuratedMix:
        """What the mixer needs: parent of each unit (the residue for a top-level one), SW track of each folded head
        and the residue itself when "other" holds units."""
        units = self.all_units()
        return CuratedMix(
            parents={unit.key: unit.parent for unit in units},
            folds={head.key: fold.target for fold in self.folds for head in fold.heads if head.is_folded},
            residue=OTHERS_STEM if units else None)

    def source_files(self) -> dict[str, str]:
        """The file of each curated source of the mixer (units and folded heads), relative to the tracks folder."""
        files = {unit.key: unit.file for unit in self.all_units()}
        files.update({head.key: head.file for fold in self.folds for head in fold.heads if head.is_folded})
        return files


@cache
def _catalog_ids_by_name() -> dict[str, str]:
    from zapada.instruments.catalog import load_catalog

    return {instrument.name: instrument.id for instrument in load_catalog().instruments}


def instrument_for_name(name: str) -> str | None:
    """Id of the catalog entry with that exact name ("Bandoneon" gives "bandoneon"); None if there is none."""
    return _catalog_ids_by_name().get(name)


def instrument_for_choice(choice: str) -> str | None:
    """The catalog entry an answer names: a catalog sheet by its name, or a head of the taxonomy by its name (the
    suggested "Saxophone" gives its first entry, "alto-sax")."""
    instrument = instrument_for_name(choice)
    if instrument is not None:
        return instrument
    head = next((key for key, entry in TAXONOMY.items() if entry.name == choice), None)
    return None if head is None else next(iter(_head_instruments(head)), None)


def _head_instruments(head: str) -> tuple[str, ...]:
    if head in HEAD_INSTRUMENTS:
        return HEAD_INSTRUMENTS[head]
    entry = TAXONOMY.get(head)
    instrument = instrument_for_name(entry.catalog) if entry is not None and entry.catalog else None
    return () if instrument is None else (instrument,)


def _is_under(head: str, ancestor: str) -> bool:
    entry = TAXONOMY.get(head)
    while entry is not None and entry.parent is not None:
        if entry.parent == ancestor:
            return True
        entry = TAXONOMY.get(entry.parent)
    return False


def _lead_instruments(head: str, levels: dict[str, float]) -> tuple[str, ...]:
    """The catalog entries of a wind family head that stayed as a track on its own (no children passed the curation):
    those of its loudest specific head. The Winds of a funk work are a lone sax (the saxophone head at -15 dB, just
    discarded) and without an entry they went to the polyphonic roll, which added harmonics and ghost notes. A
    section with children (the Winds of a band work: trumpet and sax) is a family with children and stays in the
    roll. Without measured specific heads, none: see docs/app.md, "Winds and violin of a funk work"."""
    entry = TAXONOMY.get(head)
    if entry is None or not entry.is_family or (head != WIND_GROUP and not _is_under(head, WIND_GROUP)):
        return ()
    specific = [(level, other) for other, level in levels.items()
                if _is_under(other, head) and not TAXONOMY[other].is_family and _head_instruments(other)]
    return _head_instruments(max(specific)[1]) if specific else ()


def _head_name(head: str) -> str:
    entry = TAXONOMY.get(head)
    return head if entry is None else entry.name


@dataclass
class _Decisions:
    """The last decision of each per-head pair."""

    membership: dict[str, str] = field(default_factory=dict)
    fold: dict[str, str] = field(default_factory=dict)
    answers: dict[str, dict] = field(default_factory=dict)
    confirmed: set[str] = field(default_factory=set)
    declined: set[str] = field(default_factory=set)
    split: dict[str, str] = field(default_factory=dict)

    def split_keys(self) -> frozenset[str]:
        return frozenset(key for key, action in self.split.items() if action == SPLIT_DECISION)

    def join_keys(self) -> frozenset[str]:
        return frozenset(key for key, action in self.split.items() if action == JOIN_DECISION)


def _read_decisions(raw: list) -> _Decisions:
    decisions = _Decisions()
    for decision in raw:
        key, action = str(decision["key"]), decision["action"]
        pair = DECISION_PAIRS.get(action)
        if pair is None:
            raise ValueError(f"unknown action {action!r}")
        if pair == "membership":
            decisions.membership[key] = action
        elif pair == "fold":
            decisions.fold[key] = action
        elif pair == "split":
            decisions.split[key] = action
        elif pair == "answer":
            decisions.answers[key] = decision
            decisions.confirmed.add(key)
        elif pair == "suggestion":
            decisions.declined.add(key)
        else:
            decisions.confirmed.add(key)
    return decisions


def _make_unit(track: dict, file: str, parent: str, decisions: _Decisions, grouping: GroupingSettings,
               is_recovered: bool = False, members: tuple[CuratedUnit, ...] = (),
               head_levels: dict[str, float] | None = None) -> CuratedUnit:
    """A unit with its entries. `head_levels` (the level of each head) only in a unit that sounds alone: a winds family
    head takes there the entries of its strongest specific head (`_lead_instruments`)."""
    key, head = str(track["key"]), str(track["head"])
    instruments = _head_instruments(head) or (_lead_instruments(head, head_levels) if head_levels else ())
    answer = decisions.answers.get(key)
    is_doubtful = bool(track.get("doubtful")) and answer is None
    name = str(track["name"])
    is_asked = answer is None and not is_doubtful and not members and key not in decisions.declined
    suggestion = parse_suggestion(track.get("suggestion")) if is_asked else None
    if answer is not None:
        name = str(answer["choice"])
        instruments = tuple(dict.fromkeys(filter(None, (answer.get("instrument"), *instruments))))
    raw_explained = (track.get("subdivision") or {}).get("explained") if track.get("children") else None
    explained = None if raw_explained is None else float(raw_explained)
    decision = decisions.split.get(key)
    return CuratedUnit(
        key=key, name=name, head=head, family=str(track["family"]), file=file, parent=parent,
        level_db=float(track["level_db"]), instrument=instruments[0] if instruments else None, instruments=instruments,
        is_doubtful=is_doubtful, suggestion=suggestion,
        question=parse_question(track.get("question")) if is_doubtful else None,
        candidates=tuple(track.get("candidates") or ()) if is_doubtful else (),
        is_confirmed=key in decisions.confirmed or (is_recovered and not is_doubtful), is_recovered=is_recovered,
        also_in=tuple(track.get("also_in") or ()), members=members,
        is_split=is_family_split(decision, explained, len(members), grouping), explained=explained,
        is_split_by_rule=is_split_by_rule(explained, len(members), grouping), split_decision=decision,
        answer=None if answer is None else str(answer["choice"]),
        answer_instrument=None if answer is None or not answer.get("instrument") else str(answer["instrument"]))


def _promoted(unit: CuratedUnit) -> CuratedUnit:
    """R2: a split family left with a single member (the other ones removed) shows as that member, in its place."""
    if unit.is_split and len(unit.members) == 1:
        return _promoted(replace(unit.members[0], parent=unit.parent))
    return unit


def _read_unit(raw: dict, parent: str, files: dict[str, str], decisions: _Decisions, grouping: GroupingSettings,
               head_levels: dict[str, float], removed: list[dict]) -> CuratedUnit | None:
    """A unit of the stored tree with its members, or None if the person removed it (it and every unit under it go
    to `removed`)."""
    key = str(raw["key"])
    if decisions.membership.get(key) == "remove":
        removed.extend(_subtree(raw))
        return None
    members = tuple(unit for child in raw.get("children", [])
                    if (unit := _read_unit(child, key, files, decisions, grouping, head_levels, removed)) is not None)
    return _promoted(_make_unit(raw, _unit_file(files, key), parent, decisions, grouping, members=members,
                                head_levels=None if raw.get("children") else head_levels))


def _read_top_units(raw: dict, files: dict[str, str], decisions: _Decisions, grouping: GroupingSettings,
                    head_levels: dict[str, float], removed: list[dict],
                    replaced: list[DiscardedHead]) -> list[CuratedUnit]:
    """The units a top-level node of the stored tree stands as. A family of SPLIT_FAMILY_HEADS (Winds) is never a
    group: when its children tell it apart clearly (they explain it at least as much as the split threshold) they
    replace it, each a family of its own (Brass, Woodwinds), and its head goes to `replaced`; otherwise it is one
    track, with its children inside it (in `replaced`). A split or join on it does not apply."""
    children = raw.get("children") or []
    if str(raw["head"]) not in SPLIT_FAMILY_HEADS or not children:
        unit = _read_unit(raw, OTHERS_STEM, files, decisions, grouping, head_levels, removed)
        return [] if unit is None else [unit]
    explained = float((raw.get("subdivision") or {}).get("explained") or 0.0)
    if explained >= grouping.split_threshold:
        names = " and ".join(str(child["name"]) for child in children)
        replaced.append(_replaced_head(raw, f"split into {names}"))
        return [unit for child in children
                if (unit := _read_unit(child, OTHERS_STEM, files, decisions, grouping, head_levels, removed))
                is not None]
    replaced.extend(_replaced_head(node, f"inside {raw['name']}") for child in children for node in _subtree(child))
    whole = {name: value for name, value in raw.items() if name not in ("children", "subdivision")}
    unit = _read_unit({**whole, "children": []}, OTHERS_STEM, files, decisions, grouping, head_levels, removed)
    return [] if unit is None else [unit]


def _replaced_head(node: dict, reason: str) -> DiscardedHead:
    """A head that is not a track because Winds stands for it or it stands for Winds: never recovered."""
    return DiscardedHead(str(node["key"]), str(node["name"]), REPLACED_KIND, reason, float(node["level_db"]), False)


def _container_keys(units: list[dict]) -> dict[str, tuple[str, ...]]:
    """The keys of the stored units that hold each unit of the stored tree, nearest first, ending in the residue."""
    chains: dict[str, tuple[str, ...]] = {}
    pending = [(raw, (OTHERS_STEM,)) for raw in units]
    while pending:
        raw, chain = pending.pop()
        key = str(raw["key"])
        chains[key] = chain
        pending.extend((child, (key, *chain)) for child in raw.get("children", []))
    return chains


def _subtree(raw: dict) -> list[dict]:
    return [raw, *(node for child in raw.get("children", []) for node in _subtree(child))]


def _recovered_track(discarded: dict) -> dict:
    """A discarded track that returns as a unit: its name and family from the taxonomy; if it is ambiguous, doubtful
    with its question (a discarded viola returns asking "viola or violin?")."""
    head = str(discarded["head"])
    entry = TAXONOMY.get(head)
    ambiguity = AMBIGUOUS.get(head)
    return {"key": discarded["key"], "head": head, "name": ambiguity["name"] if ambiguity else _head_name(head),
            "family": entry.family if entry is not None else "generic", "level_db": discarded["level_db"],
            "doubtful": ambiguity is not None,
            "question": DoubtQuestion(QUESTION_AMBIGUOUS, head).to_dict() if ambiguity else None,
            "candidates": ambiguity["candidates"] if ambiguity else []}


def _unit_file(files: dict[str, str], key: str) -> str:
    if key not in files:
        raise KeyError(f"the unit {key} has no file in heads")
    return files[key]


def _stem_discards(stems: StemCuration | None) -> list[DiscardedHead]:
    """The SW tracks in Discarded: they keep sounding in the mix and all of them can be recovered."""
    if stems is None:
        return []
    return [DiscardedHead(str(entry["key"]), str(entry["stem_name"]), str(entry["kind"]), str(entry["reason"]),
                          float(entry["level_db"]), True)
            for entry in stems.discarded_entries()]


def _drums_question(stems: StemCuration | None) -> CuratedUnit | None:
    """The question "drum kit or percussion?" as a doubtful unit (without a parent: it is not a mixer row)."""
    if stems is None or not stems.is_drums_doubtful or not stems.is_kept("drums"):
        return None
    return CuratedUnit(key=stem_key("drums"), name=DRUMS_DOUBT_NAME, head="drums", family="percussion",
                       file=f"drums.{STEM_FORMAT}", parent="", level_db=stems.levels.get("drums", 0.0),
                       is_doubtful=True, question=DoubtQuestion(QUESTION_DRUMS_KIND, "drums"),
                       candidates=tuple(DRUMS_CANDIDATES))


def _stem_questions(stems: StemCuration | None) -> tuple[CuratedUnit, ...]:
    """One question per kept first-pass track the classifier hears as an instrument of another family than its name
    ("what is this track?"), until the person answers. The candidates are what the track is called, what the classifier
    hears (the instruments its doubt lists, if it has one) and the other labels it scored highest."""
    if stems is None or not stems.naming:
        return ()
    questions = []
    for key in stems.naming.get("tracks", {}):
        stem = stem_of_key(key)
        heard = doubtful_head(stem, stems.naming) if stem is not None else None
        own = default_head(stem) if stem is not None else None
        if heard is None or own is None or stem in stems.stem_answers or not stems.is_kept(stem):
            continue
        top = [str(label["head"]) for label in stems.naming["tracks"][key].get("top", ())]
        heard_names = AMBIGUOUS[heard]["candidates"] if heard in AMBIGUOUS else [TAXONOMY[heard].name]
        names = [TAXONOMY[own].name, *heard_names, *(TAXONOMY[head].name for head in top if head in TAXONOMY)]
        questions.append(CuratedUnit(
            key=key, name=f"{TAXONOMY[own].name} (doubtful)", head=own, family=TAXONOMY[own].family,
            file=f"{stem}.{STEM_FORMAT}", parent="", level_db=stems.levels.get(stem, 0.0), is_doubtful=True,
            question=DoubtQuestion(QUESTION_STEM_HEARD_KIND, own, (heard,)), candidates=tuple(dict.fromkeys(names))))
    return tuple(questions)


def build_curated_tracks(payload: dict, grouping: GroupingSettings = DEFAULT_GROUPING) -> CuratedTracks:
    """Units, folds and discarded tracks of an already read curation.json, with the user's decisions and the grouping
    settings applied."""
    stems = stem_curation_from_payload(payload)
    sensitivity = str(payload.get("sensitivity", DEFAULT_SENSITIVITY))
    decisions = _read_decisions(payload.get("user_decisions", []))
    if "heads" not in payload:
        return CuratedTracks(discarded=tuple(_stem_discards(stems)), stems=stems,
                             drums_question=_drums_question(stems), stem_questions=_stem_questions(stems),
                             sensitivity=sensitivity, split_sections=decisions.split_keys(),
                             joined_sections=decisions.join_keys(), grouping=grouping)
    files = {str(head["key"]): str(head["file"]) for head in payload["heads"]}
    head_levels = {str(head["head"]): float(head["level_db"]) for head in payload["heads"]
                   if str(head["head"]) in TAXONOMY}
    removed: list[dict] = []
    replaced: list[DiscardedHead] = []
    containers = _container_keys(payload["units"])
    units = [unit for raw in payload["units"]
             for unit in _read_top_units(raw, files, decisions, grouping, head_levels, removed, replaced)]
    discarded: list[DiscardedHead] = [
        *replaced,
        *(DiscardedHead(str(track["key"]), str(track["name"]), REMOVED_KIND, "", float(track["level_db"]),
                        track["key"] in files, containers.get(str(track["key"]), (OTHERS_STEM,)))
          for track in removed)]
    for item in payload["discarded"]:
        key = str(item["key"])
        # Winds is never a track (decision of docs/formats.md, "Track tree"): its head is not recovered.
        is_recoverable = key in files and str(item["head"]) not in SPLIT_FAMILY_HEADS
        if decisions.membership.get(key) == "recover" and is_recoverable:
            units.append(_make_unit(_recovered_track(item), files[key], OTHERS_STEM, decisions, grouping,
                                    is_recovered=True, head_levels=head_levels))
            continue
        discarded.append(DiscardedHead(key, _head_name(str(item["head"])), str(item["kind"]), str(item["reason"]),
                                       float(item["level_db"]), is_recoverable))
    folds = tuple(
        CuratedFold(str(fold["target"]), float(fold["delta_db"]), tuple(
            FoldedHead(str(key), _head_name(str(key).split("/", 1)[-1]), _unit_file(files, str(key)),
                       decisions.fold.get(str(key)) != "unfold")
            for key in fold["heads"]))
        for fold in payload["folds"])
    family_keys = {family.key for unit in units for family in unit.family_units()}
    return CuratedTracks(tuple(units), folds, tuple(_stem_discards(stems) + discarded), stems, _drums_question(stems),
                         _stem_questions(stems), sensitivity, decisions.split_keys() - family_keys,
                         decisions.join_keys() - family_keys, grouping, True)


def kept_heads(payload: dict) -> list[str]:
    """The heads of the tracks the curation of "other" keeps in a curation.json already read, once each and in tree
    order: a split family by its instruments, a joined one by its own head. The instruments the import says the Mega
    found."""
    return list(dict.fromkeys(unit.head for unit in build_curated_tracks(payload).all_units() if not unit.children))


def split_sections(curated: CuratedTracks | None) -> frozenset[str]:
    """The sections whose lines are tracks of their own: those the user split (none in a work without curation)."""
    return frozenset() if curated is None else curated.split_sections


def read_curated_tracks(path: Path, grouping: GroupingSettings = DEFAULT_GROUPING) -> CuratedTracks | None:
    """The curated tracks of a work, read with the person's grouping settings; None if it has no curation.json
    (stages not run). A broken file or one missing a field is CodedError("curation-unreadable"), one of another
    version `outdated-format`."""
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error
    check_format(payload, CURATION_VERSION, path)
    try:
        required = ("user_decisions", *(MEGA_REQUIRED_FIELDS if "heads" in payload or "mix" not in payload else ()))
        missing = [name for name in required if name not in payload]
        if missing:
            raise KeyError(f"missing {', '.join(missing)}")
        return build_curated_tracks(payload, grouping)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error


def read_current_curated_tracks(path: Path, grouping: GroupingSettings = DEFAULT_GROUPING) -> CuratedTracks | None:
    """The curated tracks the work shows (its parts and its multitrack lanes): like `read_curated_tracks`, but a
    curation.json of another format counts as none. The Steps panel reports it as made by an older version and
    Reprocess writes it again; until then the work shows its separated tracks as stems.json lists them, as the mixer
    does. A broken file still raises."""
    try:
        return read_curated_tracks(path, grouping)
    except CodedError as error:
        if not is_outdated_format(error):
            raise
        LOGGER.info("Showing the tracks of stems.json until the curation is redone: %s", error)
        return None


def record_curation_decision(path: Path, key: str, action: str, choice: str | None = None,
                             instrument: str | None = None, at: datetime | None = None) -> None:
    """Saves a user decision in `user_decisions` (under the file lock: read, change and write to a temporary file that
    is renamed). Deletes the previous one of the same pair for that head or track. `recover` only applies to heads with
    saved audio and to SW tracks ("mix/<track>", which always have audio); `answer` needs `choice`; `split` and `join`
    take a family (its instruments) or a section track (its lines); anything else is a programming error
    (ValueError)."""
    if action == "answer" and not choice:
        raise ValueError("an answer needs the chosen candidate")
    _record_decisions(path, [(key, action)], at, choice, instrument)


def record_curation_decisions(path: Path, decisions: list[tuple[str, str]], at: datetime | None = None) -> None:
    """Saves several decisions (key, action) at once, under one lock: the answer to the split question of the mode
    `ask-once` (a `split` or a `join` for each family of `CuratedTracks.split_question`). `answer` is not accepted
    here (it needs its choice)."""
    if any(action == "answer" for _, action in decisions):
        raise ValueError("an answer needs the chosen candidate: use record_curation_decision")
    _record_decisions(path, decisions, at)


def _record_decisions(path: Path, changes: list[tuple[str, str]], at: datetime | None, choice: str | None = None,
                      instrument: str | None = None) -> None:
    for _, action in changes:
        if action not in DECISION_PAIRS:
            raise ValueError(f"unknown action {action!r}")
    with file_lock(path):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            check_format(payload, CURATION_VERSION, path)
            decisions = list(payload["user_decisions"])
            files = {str(head["key"]) for head in payload.get("heads", [])}
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CodedError("curation-unreadable", str(error), path=str(path)) from error
        stamp = (at or datetime.now()).isoformat(timespec="seconds")
        for key, action in changes:
            if action == "recover" and key not in files and stem_of_key(key) is None:
                raise ValueError(f"the head {key} kept no audio: it cannot be recovered")
            if action == "recover" and key.rsplit("/", 1)[-1] in SPLIT_FAMILY_HEADS:
                raise ValueError(f"the head {key} stands as its families: it cannot be recovered")
            pair = DECISION_PAIRS[action]
            decision = {"key": key, "action": action, "at": stamp}
            if action == "answer":
                decision.update(choice=choice, instrument=instrument)
            decisions = [previous for previous in decisions
                         if not (previous.get("key") == key and DECISION_PAIRS.get(previous.get("action")) == pair)]
            decisions.append(decision)
        payload["user_decisions"] = decisions
        write_json_atomically(path, payload)
