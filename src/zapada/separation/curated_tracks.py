"""Curated tracks for the mixer: what curate-stems (the 6 SW tracks) and separate-others (the heads of "others") left
in curation.json, with the user's decisions applied. No Qt. Contract in docs/formats.md
("Curation").

`read_curated_tracks` builds the units (children of Others, and those of a family as children of their family), the
folds into the SW tracks, the discarded ones (SW tracks and heads) and the drums question, without curating again. A
family stays as one track until the user splits it into its instruments (the `split` decision), and a section stays as
one track until the user splits it into its lines.
`record_curation_decision` saves what the user decides from the Tracks panel in `user_decisions`, without touching
the rest of the file."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from pathlib import Path

from zapada.audio.mix_state import CuratedMix
from zapada.errors import CodedError
from zapada.files import file_lock, write_json_atomically
from zapada.formats import CURATION_VERSION, check_format, is_outdated_format
from zapada.separation.curation import AMBIGUOUS, QUESTION_AMBIGUOUS, TAXONOMY, DoubtQuestion, parse_question
from zapada.separation.stem_curation import (
    DEFAULT_SENSITIVITY,
    DRUMS_CANDIDATES,
    DRUMS_DOUBT_NAME,
    QUESTION_DRUMS_KIND,
    StemCuration,
    stem_curation_from_payload,
    stem_key,
    stem_of_key,
)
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
    """A new track of Other: its key (the head, "other/saxophone"), visible name, suggested catalog entry and the ones
    it may be, file (relative to the tracks folder), parent (Other or its family) and the state of its questions. A
    family keeps its instruments in `members`; they are its `children` (tracks of their own) only when the user split
    it, otherwise the family is one track with their sum. `suggestion` is the instrument a family track heard as a
    single instrument sounds like, pending the user's answer (track_naming.py); a family with members never has one,
    it is offered the split instead."""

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

    @property
    def is_family(self) -> bool:
        return bool(self.members)

    @property
    def children(self) -> tuple[CuratedUnit, ...]:
        """The instruments of a family that are tracks of their own: its members once split, none while joined."""
        return self.members if self.is_split else ()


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
    the user took it out: its sound stays inside Other) and whether it can be recovered (only the ones that kept
    audio)."""

    key: str
    name: str
    kind: str
    reason: str
    level_db: float
    is_recoverable: bool


@dataclass(frozen=True)
class CuratedTracks:
    """The Others units, the folds, the discarded tracks (heads and SW tracks, the latter with key "mix/<track>"), the
    curation of the SW tracks (`stems`, None until curate-stems has run), the drums question (`drums_question`,
    if EfficientAT doubted and the user did not answer), the sensitivity it was curated with and the sections the
    user split into their lines (`split_sections`, the track of each one: "vocals", "other/trumpet")."""

    units: tuple[CuratedUnit, ...] = ()
    folds: tuple[CuratedFold, ...] = ()
    discarded: tuple[DiscardedHead, ...] = ()
    stems: StemCuration | None = None
    drums_question: CuratedUnit | None = None
    sensitivity: str = DEFAULT_SENSITIVITY
    split_sections: frozenset[str] = frozenset()

    def is_stem_kept(self, stem: str) -> bool:
        """The SW track is a mixer row (without SW curation, all of them are)."""
        return self.stems is None or self.stems.is_kept(stem)

    @property
    def is_percussion(self) -> bool:
        return self.stems is not None and self.stems.is_percussion

    def all_units(self) -> tuple[CuratedUnit, ...]:
        """All units, each family followed by its children."""
        return tuple(unit for top in self.units for unit in (top, *top.children))

    def unit(self, key: str) -> CuratedUnit | None:
        return next((unit for unit in self.all_units() if unit.key == key), None)

    def families(self) -> tuple[CuratedUnit, ...]:
        """The families with their instruments, split or joined."""
        return tuple(unit for unit in self.units if unit.is_family)

    def is_section_split(self, section: str) -> bool:
        """Whether the user split that section into its lines (a section stays as one track until then)."""
        return section in self.split_sections

    def questions(self) -> tuple[CuratedUnit, ...]:
        """The questions the user has not answered yet: the drums one, the doubtful units and the family tracks with a
        suggested name."""
        drums = (self.drums_question,) if self.drums_question is not None else ()
        return (*drums, *(unit for unit in self.all_units() if unit.is_doubtful or unit.suggestion is not None))

    def fold_of(self, target: str) -> CuratedFold | None:
        return next((fold for fold in self.folds if fold.target == target), None)

    def mix(self) -> CuratedMix:
        """What the mixer needs: parent of each unit, SW track of each folded head."""
        return CuratedMix(
            parents={unit.key: unit.parent for unit in self.all_units()},
            folds={head.key: fold.target for fold in self.folds for head in fold.heads if head.is_folded})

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
        return frozenset(key for key, action in self.split.items() if action == "split")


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


def _make_unit(track: dict, file: str, parent: str, decisions: _Decisions, is_recovered: bool = False,
               members: tuple[CuratedUnit, ...] = (),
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
    return CuratedUnit(
        key=key, name=name, head=head, family=str(track["family"]), file=file, parent=parent,
        level_db=float(track["level_db"]), instrument=instruments[0] if instruments else None, instruments=instruments,
        is_doubtful=is_doubtful, suggestion=suggestion,
        question=parse_question(track.get("question")) if is_doubtful else None,
        candidates=tuple(track.get("candidates") or ()) if is_doubtful else (),
        is_confirmed=key in decisions.confirmed or (is_recovered and not is_doubtful), is_recovered=is_recovered,
        also_in=tuple(track.get("also_in") or ()), members=members,
        is_split=bool(members) and decisions.split.get(key) == "split")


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


def build_curated_tracks(payload: dict) -> CuratedTracks:
    """Units, folds and discarded tracks of an already read curation.json, with the user's decisions applied."""
    stems = stem_curation_from_payload(payload)
    sensitivity = str(payload.get("sensitivity", DEFAULT_SENSITIVITY))
    decisions = _read_decisions(payload.get("user_decisions", []))
    if "heads" not in payload:
        return CuratedTracks(discarded=tuple(_stem_discards(stems)), stems=stems, drums_question=_drums_question(stems),
                             sensitivity=sensitivity, split_sections=decisions.split_keys())
    files = {str(head["key"]): str(head["file"]) for head in payload["heads"]}
    head_levels = {str(head["head"]): float(head["level_db"]) for head in payload["heads"]
                   if str(head["head"]) in TAXONOMY}
    units: list[CuratedUnit] = []
    removed: list[dict] = []
    for raw_unit in payload["units"]:
        track = raw_unit["track"]
        is_family = raw_unit.get("kind") == "family" and bool(raw_unit.get("children"))
        is_family_removed = decisions.membership.get(track["key"]) == "remove"
        children = []
        for child in raw_unit.get("children", []) if is_family else []:
            if decisions.membership.get(child["key"]) == "remove" or is_family_removed:
                removed.append(child)
                continue
            children.append(_make_unit(child, _unit_file(files, child["key"]), track["key"], decisions))
        if is_family_removed:
            removed.append(track)
            continue
        units.append(_make_unit(track, _unit_file(files, track["key"]), OTHERS_STEM, decisions,
                                members=tuple(children),
                                head_levels=None if is_family else head_levels))
    discarded: list[DiscardedHead] = [
        DiscardedHead(str(track["key"]), str(track["name"]), REMOVED_KIND, "", float(track["level_db"]),
                      track["key"] in files)
        for track in removed]
    for item in payload["discarded"]:
        key = str(item["key"])
        if decisions.membership.get(key) == "recover" and key in files:
            units.append(_make_unit(_recovered_track(item), files[key], OTHERS_STEM, decisions, is_recovered=True,
                                    head_levels=head_levels))
            continue
        discarded.append(DiscardedHead(key, _head_name(str(item["head"])), str(item["kind"]), str(item["reason"]),
                                       float(item["level_db"]), key in files))
    folds = tuple(
        CuratedFold(str(fold["target"]), float(fold["delta_db"]), tuple(
            FoldedHead(str(key), _head_name(str(key).split("/", 1)[-1]), _unit_file(files, str(key)),
                       decisions.fold.get(str(key)) != "unfold")
            for key in fold["heads"]))
        for fold in payload["folds"])
    family_keys = {unit.key for unit in units if unit.is_family}
    return CuratedTracks(tuple(units), folds, tuple(_stem_discards(stems) + discarded), stems, _drums_question(stems),
                         sensitivity, decisions.split_keys() - family_keys)


def split_sections(curated: CuratedTracks | None) -> frozenset[str]:
    """The sections whose lines are tracks of their own: those the user split (none in a work without curation)."""
    return frozenset() if curated is None else curated.split_sections


def read_curated_tracks(path: Path) -> CuratedTracks | None:
    """The curated tracks of a work; None if it has no curation.json (stages not run). A broken file or one missing a
    field is CodedError("curation-unreadable"), one of another version `outdated-format`."""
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
        return build_curated_tracks(payload)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error


def read_current_curated_tracks(path: Path) -> CuratedTracks | None:
    """The curated tracks the work shows (its parts and its multitrack lanes): like `read_curated_tracks`, but a
    curation.json of another format counts as none. The Steps panel reports it as made by an older version and
    Reprocess writes it again; until then the work shows its separated tracks as stems.json lists them, as the mixer
    does. A broken file still raises."""
    try:
        return read_curated_tracks(path)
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
    pair = DECISION_PAIRS.get(action)
    if pair is None:
        raise ValueError(f"unknown action {action!r}")
    if action == "answer" and not choice:
        raise ValueError("an answer needs the chosen candidate")
    with file_lock(path):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            check_format(payload, CURATION_VERSION, path)
            decisions = list(payload["user_decisions"])
            files = {str(head["key"]) for head in payload.get("heads", [])}
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CodedError("curation-unreadable", str(error), path=str(path)) from error
        if action == "recover" and key not in files and stem_of_key(key) is None:
            raise ValueError(f"the head {key} kept no audio: it cannot be recovered")
        decision = {"key": key, "action": action, "at": (at or datetime.now()).isoformat(timespec="seconds")}
        if action == "answer":
            decision.update(choice=choice, instrument=instrument)
        payload["user_decisions"] = [
            previous for previous in decisions
            if not (previous.get("key") == key and DECISION_PAIRS.get(previous.get("action")) == pair)] + [decision]
        write_json_atomically(path, payload)
