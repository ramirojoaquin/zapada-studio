"""Pistas curadas para el mezclador: lo que dejaron curate-stems (las 6 pistas de SW) y separate-others (las cabezas
de "otros") en curation.json, con las decisiones del usuario aplicadas (MEGA-09 a MEGA-14). Sin Qt. Contrato en
docs/formats.md ("Curación").

`read_curated_tracks` arma las unidades (hijas de Otros, y las de una familia hijas de su familia), los
pliegues en las pistas SW, las descartadas (pistas de SW y cabezas) y la pregunta de la batería, sin volver a curar.
`record_curation_decision` guarda lo que el usuario decide desde el panel Pistas en `user_decisions`, sin tocar el
resto del archivo."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from pathlib import Path

from zapada.audio.mix_state import CuratedMix
from zapada.errors import CodedError
from zapada.files import file_lock, write_json_atomically
from zapada.separation.curation import (
    AMBIGUOUS,
    QUESTION_AMBIGUOUS,
    READABLE_CURATION_VERSIONS,
    TAXONOMY,
    DoubtQuestion,
    parse_question,
)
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

# Acciones de user_decisions y el par al que pertenece cada una: por cabeza vale la última de cada par.
DECISION_PAIRS = {"recover": "membership", "remove": "membership", "unfold": "fold", "fold": "fold",
                  "answer": "answer", "confirm": "confirm"}
# Campos del Mega: un curation.json sin "heads" solo tiene la parte de SW (separate-others todavía no corrió).
MEGA_REQUIRED_FIELDS = ("heads", "units", "discarded", "folds")
# Tipo de una descartada que sacó el usuario (las demás vienen de la curación: empty, leak, redundant, minor).
REMOVED_KIND = "removed"
# Raíz de la taxonomía de los vientos: sus cabezas de familia, solas, toman la ficha de su cabeza más fuerte.
WIND_GROUP = "wind"
# Fichas del catálogo que puede ser una cabeza sin ficha propia (o con variantes): la primera es la sugerida.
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
    it may be, file (relative to the tracks folder), parent (Other or its family) and the state of its questions."""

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
    question: DoubtQuestion | None = None
    candidates: tuple[str, ...] = ()
    is_confirmed: bool = False
    is_recovered: bool = False
    also_in: tuple[str, ...] = ()
    children: tuple[CuratedUnit, ...] = ()


@dataclass(frozen=True)
class FoldedHead:
    """Una cabeza de Otros plegada en una pista SW (MEGA-07); `is_folded` False si el usuario la devolvió a Otros."""

    key: str
    name: str
    file: str
    is_folded: bool = True


@dataclass(frozen=True)
class CuratedFold:
    """Lo que Otros suma a una pista SW: la ganancia sumada (`delta_db`) y sus cabezas."""

    target: str
    delta_db: float
    heads: tuple[FoldedHead, ...]


@dataclass(frozen=True)
class DiscardedHead:
    """A head that is not a track: the curation's kind and reason text (or the `removed` kind, without a reason, when
    the user took it out: its sound stays inside Other) and whether it can be recovered (only the ones that kept
    audio, MEGA-03)."""

    key: str
    name: str
    kind: str
    reason: str
    level_db: float
    is_recoverable: bool


@dataclass(frozen=True)
class CuratedTracks:
    """Las unidades de Otros, los pliegues, las descartadas (cabezas y pistas de SW, estas con clave "mix/<pista>"),
    la curación de las pistas de SW (`stems`, None en una obra anterior a curate-stems), la pregunta de la batería
    (`drums_question`, si EfficientAT dudó y el usuario no contestó) y la sensibilidad con que se curó."""

    units: tuple[CuratedUnit, ...] = ()
    folds: tuple[CuratedFold, ...] = ()
    discarded: tuple[DiscardedHead, ...] = ()
    stems: StemCuration | None = None
    drums_question: CuratedUnit | None = None
    sensitivity: str = DEFAULT_SENSITIVITY

    def is_stem_kept(self, stem: str) -> bool:
        """La pista de SW es una fila del mezclador (sin curación de SW, todas lo son)."""
        return self.stems is None or self.stems.is_kept(stem)

    @property
    def is_percussion(self) -> bool:
        return self.stems is not None and self.stems.is_percussion

    def all_units(self) -> tuple[CuratedUnit, ...]:
        """Todas las unidades, cada familia seguida de sus hijas."""
        return tuple(unit for top in self.units for unit in (top, *top.children))

    def unit(self, key: str) -> CuratedUnit | None:
        return next((unit for unit in self.all_units() if unit.key == key), None)

    def questions(self) -> tuple[CuratedUnit, ...]:
        """Las preguntas que el usuario todavía no contestó: la de la batería y las unidades dudosas (MEGA-10)."""
        drums = (self.drums_question,) if self.drums_question is not None else ()
        return (*drums, *(unit for unit in self.all_units() if unit.is_doubtful))

    def fold_of(self, target: str) -> CuratedFold | None:
        return next((fold for fold in self.folds if fold.target == target), None)

    def mix(self) -> CuratedMix:
        """Lo que el mezclador necesita: madre de cada unidad, pista SW de cada cabeza plegada."""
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
    """Id de la ficha del catálogo con ese nombre exacto ("Bandoneón" da "bandoneon"); None si no hay."""
    return _catalog_ids_by_name().get(name)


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
    roll. Without measured specific heads, none: see docs/app.md, "Vientos y violín de una obra de funk"."""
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
    """La última decisión de cada par por cabeza."""

    membership: dict[str, str] = field(default_factory=dict)
    fold: dict[str, str] = field(default_factory=dict)
    answers: dict[str, dict] = field(default_factory=dict)
    confirmed: set[str] = field(default_factory=set)


def _read_decisions(raw: list) -> _Decisions:
    decisions = _Decisions()
    for decision in raw:
        key, action = str(decision["key"]), decision["action"]
        pair = DECISION_PAIRS.get(action)
        if pair is None:
            raise ValueError(f"acción desconocida {action!r}")
        if pair == "membership":
            decisions.membership[key] = action
        elif pair == "fold":
            decisions.fold[key] = action
        elif pair == "answer":
            decisions.answers[key] = decision
            decisions.confirmed.add(key)
        else:
            decisions.confirmed.add(key)
    return decisions


def _make_unit(track: dict, file: str, parent: str, decisions: _Decisions, is_recovered: bool = False,
               children: tuple[CuratedUnit, ...] = (),
               head_levels: dict[str, float] | None = None) -> CuratedUnit:
    """Una unidad con sus fichas. `head_levels` (el nivel de cada cabeza) solo en una unidad que suena sola: una
    cabeza de familia de vientos toma ahí las fichas de su cabeza específica más fuerte (`_lead_instruments`)."""
    key, head = str(track["key"]), str(track["head"])
    instruments = _head_instruments(head) or (_lead_instruments(head, head_levels) if head_levels else ())
    answer = decisions.answers.get(key)
    is_doubtful = bool(track.get("doubtful")) and answer is None
    name = str(track["name"])
    if answer is not None:
        name = str(answer["choice"])
        instruments = tuple(dict.fromkeys(filter(None, (answer.get("instrument"), *instruments))))
    return CuratedUnit(
        key=key, name=name, head=head, family=str(track["family"]), file=file, parent=parent,
        level_db=float(track["level_db"]), instrument=instruments[0] if instruments else None, instruments=instruments,
        is_doubtful=is_doubtful, question=parse_question(track.get("question")) if is_doubtful else None,
        candidates=tuple(track.get("candidates") or ()) if is_doubtful else (),
        is_confirmed=key in decisions.confirmed or (is_recovered and not is_doubtful), is_recovered=is_recovered,
        also_in=tuple(track.get("also_in") or ()), children=children)


def _recovered_track(discarded: dict) -> dict:
    """Una descartada que vuelve como unidad: su nombre y familia de la taxonomía; si es ambigua, dudosa con su
    pregunta (una viola descartada vuelve preguntando "¿viola o violín?")."""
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
        raise KeyError(f"la unidad {key} no tiene archivo en heads")
    return files[key]


def _stem_discards(stems: StemCuration | None) -> list[DiscardedHead]:
    """Las pistas de SW en Descartadas: siguen sonando en la mezcla y se pueden recuperar todas."""
    if stems is None:
        return []
    return [DiscardedHead(str(entry["key"]), str(entry["stem_name"]), str(entry["kind"]), str(entry["reason"]),
                          float(entry["level_db"]), True)
            for entry in stems.discarded_entries()]


def _drums_question(stems: StemCuration | None) -> CuratedUnit | None:
    """La pregunta "¿batería o percusión?" como una unidad dudosa (sin madre: no es una fila del mezclador)."""
    if stems is None or not stems.is_drums_doubtful or not stems.is_kept("drums"):
        return None
    return CuratedUnit(key=stem_key("drums"), name=DRUMS_DOUBT_NAME, head="drums", family="percussion",
                       file=f"drums.{STEM_FORMAT}", parent="", level_db=stems.levels.get("drums", 0.0),
                       is_doubtful=True, question=DoubtQuestion(QUESTION_DRUMS_KIND, "drums"),
                       candidates=tuple(DRUMS_CANDIDATES))


def build_curated_tracks(payload: dict) -> CuratedTracks:
    """Unidades, pliegues y descartadas de un curation.json ya leído, con las decisiones del usuario aplicadas."""
    stems = stem_curation_from_payload(payload)
    sensitivity = str(payload.get("sensitivity", DEFAULT_SENSITIVITY))
    if "heads" not in payload:
        return CuratedTracks(discarded=tuple(_stem_discards(stems)), stems=stems, drums_question=_drums_question(stems),
                             sensitivity=sensitivity)
    files = {str(head["key"]): str(head["file"]) for head in payload["heads"]}
    head_levels = {str(head["head"]): float(head["level_db"]) for head in payload["heads"]
                   if str(head["head"]) in TAXONOMY}
    decisions = _read_decisions(payload["user_decisions"])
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
                                children=tuple(children),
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
    return CuratedTracks(tuple(units), folds, tuple(_stem_discards(stems) + discarded), stems, _drums_question(stems),
                         sensitivity)


def read_curated_tracks(path: Path) -> CuratedTracks | None:
    """Las pistas curadas de una obra; None si no tiene curation.json (obra v1 o etapas sin correr). Un archivo roto, de
    otra versión o sin un campo es CodedError("curation-unreadable")."""
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") not in READABLE_CURATION_VERSIONS:
            raise ValueError(f"versión {payload.get('version')!r}")
        required = ("user_decisions", *(MEGA_REQUIRED_FIELDS if "heads" in payload or "mix" not in payload else ()))
        missing = [name for name in required if name not in payload]
        if missing:
            raise KeyError(f"faltan {', '.join(missing)}")
        return build_curated_tracks(payload)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error


def record_curation_decision(path: Path, key: str, action: str, choice: str | None = None,
                             instrument: str | None = None, at: datetime | None = None) -> None:
    """Guarda una decisión del usuario en `user_decisions` (bajo el candado del archivo: lectura, cambio y escritura a
    un temporal que se renombra). Borra la anterior del mismo par para esa cabeza o pista. `recover` solo vale para
    cabezas con audio guardado y para las pistas de SW ("mix/<pista>", siempre tienen audio); `answer` necesita
    `choice`; lo demás es un error de programación (ValueError)."""
    pair = DECISION_PAIRS.get(action)
    if pair is None:
        raise ValueError(f"acción desconocida {action!r}")
    if action == "answer" and not choice:
        raise ValueError("una respuesta necesita el candidato elegido")
    with file_lock(path):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            decisions = list(payload["user_decisions"])
            files = {str(head["key"]) for head in payload.get("heads", [])}
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CodedError("curation-unreadable", str(error), path=str(path)) from error
        if action == "recover" and key not in files and stem_of_key(key) is None:
            raise ValueError(f"la cabeza {key} no guardó audio: no se puede recuperar")
        decision = {"key": key, "action": action, "at": (at or datetime.now()).isoformat(timespec="seconds")}
        if action == "answer":
            decision.update(choice=choice, instrument=instrument)
        payload["user_decisions"] = [
            previous for previous in decisions
            if not (previous.get("key") == key and DECISION_PAIRS.get(previous.get("action")) == pair)] + [decision]
        write_json_atomically(path, payload)
