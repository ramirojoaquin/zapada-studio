"""Pistas curadas de "otros" para el mezclador: lo que dejó la etapa separate-others en curation.json con las decisiones
del usuario aplicadas (MEGA-09 a MEGA-14). Sin Qt. Contrato en docs/formats.md ("Curación de otros").

`read_curated_tracks` arma las unidades (hijas de Otros, y las de una familia subdividida hijas de su familia), los
pliegues en las pistas SW y las descartadas, sin volver a curar ni cambiar umbrales. `record_curation_decision` guarda
lo que el usuario decide desde el panel Pistas en `user_decisions`, sin tocar el resto del archivo."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from pathlib import Path

from zapada.curation import (AMBIGUOUS, CURATION_VERSION, QUESTION_AMBIGUOUS, TAXONOMY, DoubtQuestion,
                             parse_question)
from zapada.errors import CodedError
from zapada.mix_state import CuratedMix
from zapada.stems import OTHERS_STEM

# Acciones de user_decisions y el par al que pertenece cada una: por cabeza vale la última de cada par.
DECISION_PAIRS = {"recover": "membership", "remove": "membership", "unfold": "fold", "fold": "fold",
                  "answer": "answer", "confirm": "confirm"}
REQUIRED_FIELDS = ("heads", "units", "discarded", "folds", "user_decisions")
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
    """Una pista nueva de Otros: su clave (la cabeza, "other/saxophone"), nombre visible, ficha del catálogo sugerida y
    las que puede ser, archivo (relativo a la carpeta de pistas), madre (Otros o su familia) y estado de las preguntas."""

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
    children: tuple["CuratedUnit", ...] = ()
    is_subdivided_by_default: bool = False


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
    """Una cabeza que no es pista: el tipo y el motivo en texto de la curación (o el tipo `removed`, sin motivo, si la
    sacó el usuario: su sonido queda dentro de Otros) y si se puede recuperar (solo las que guardaron audio, MEGA-03)."""

    key: str
    name: str
    kind: str
    reason: str
    level_db: float
    is_recoverable: bool


@dataclass(frozen=True)
class CuratedTracks:
    units: tuple[CuratedUnit, ...] = ()
    folds: tuple[CuratedFold, ...] = ()
    discarded: tuple[DiscardedHead, ...] = ()

    def all_units(self) -> tuple[CuratedUnit, ...]:
        """Todas las unidades, cada familia seguida de sus hijas."""
        return tuple(unit for top in self.units for unit in (top, *top.children))

    def unit(self, key: str) -> CuratedUnit | None:
        return next((unit for unit in self.all_units() if unit.key == key), None)

    def questions(self) -> tuple[CuratedUnit, ...]:
        """Las unidades dudosas que el usuario todavía no contestó (MEGA-10)."""
        return tuple(unit for unit in self.all_units() if unit.is_doubtful)

    def fold_of(self, target: str) -> CuratedFold | None:
        return next((fold for fold in self.folds if fold.target == target), None)

    def mix(self) -> CuratedMix:
        """Lo que el mezclador necesita: madre de cada unidad, pista SW de cada cabeza plegada y familias que la
        curación propone subdivididas."""
        return CuratedMix(
            parents={unit.key: unit.parent for unit in self.all_units()},
            folds={head.key: fold.target for fold in self.folds for head in fold.heads if head.is_folded},
            subdivided_by_default=frozenset(unit.key for unit in self.units if unit.is_subdivided_by_default))

    def source_files(self) -> dict[str, str]:
        """Archivo de cada fuente curada del mezclador (unidades y cabezas plegadas), relativo a la carpeta de pistas."""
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
    """Las fichas de una cabeza de familia de vientos que quedó como pista sola (sin hijas que pasaran la curación):
    las de su cabeza específica más fuerte. Los Vientos de una obra de funk son un saxo solo (la cabeza saxophone a
    -15 dB, descartada por poco) y sin ficha iban al rollo polifónico, que sumaba armónicos y notas fantasma. Una
    sección con hijas (los Vientos de BAND: trompeta y saxo) es una familia con hijas y sigue en el rollo. Sin
    cabezas específicas medidas, ninguna: ver docs/app.md, "Vientos y violín de una obra de funk"."""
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
               children: tuple[CuratedUnit, ...] = (), is_subdivided_by_default: bool = False,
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
        also_in=tuple(track.get("also_in") or ()), children=children, is_subdivided_by_default=is_subdivided_by_default)


def _recovered_track(discarded: dict) -> dict:
    """Una descartada que vuelve como unidad: su nombre y familia de la taxonomía; si es ambigua, dudosa con su
    pregunta (la viola de Tango pregunta "¿viola o violín?")."""
    head = str(discarded["head"])
    entry = TAXONOMY.get(head)
    ambiguity = AMBIGUOUS.get(head)
    return {"key": discarded["key"], "head": head, "name": ambiguity["name"] if ambiguity else _head_name(head),
            "family": entry.family if entry is not None else "generic", "level_db": discarded["level_db"],
            "doubtful": ambiguity is not None, "question": DoubtQuestion(QUESTION_AMBIGUOUS, head).to_dict() if ambiguity else None,
            "candidates": ambiguity["candidates"] if ambiguity else []}


def _unit_file(files: dict[str, str], key: str) -> str:
    if key not in files:
        raise KeyError(f"la unidad {key} no tiene archivo en heads")
    return files[key]


def build_curated_tracks(payload: dict) -> CuratedTracks:
    """Unidades, pliegues y descartadas de un curation.json ya leído, con las decisiones del usuario aplicadas."""
    files = {str(head["key"]): str(head["file"]) for head in payload["heads"]}
    head_levels = {str(head["head"]): float(head["level_db"]) for head in payload["heads"] if str(head["head"]) in TAXONOMY}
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
                                is_subdivided_by_default=is_family and raw_unit.get("suggested") == "children",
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
    return CuratedTracks(tuple(units), folds, tuple(discarded))


def read_curated_tracks(path: Path) -> CuratedTracks | None:
    """Las pistas curadas de una obra; None si no tiene curation.json (obra v1 o etapa sin correr). Un archivo roto, de
    otra versión o sin un campo es CodedError("curation-unreadable")."""
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != CURATION_VERSION:
            raise ValueError(f"versión {payload.get('version')!r}")
        missing = [name for name in REQUIRED_FIELDS if name not in payload]
        if missing:
            raise KeyError(f"faltan {', '.join(missing)}")
        return build_curated_tracks(payload)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error


def record_curation_decision(path: Path, key: str, action: str, choice: str | None = None,
                             instrument: str | None = None, at: datetime | None = None) -> None:
    """Guarda una decisión del usuario en `user_decisions` (lectura, cambio y escritura a un temporal que se renombra).
    Borra la anterior del mismo par para esa cabeza. `recover` solo vale para cabezas con audio guardado y `answer`
    necesita `choice`; lo demás es un error de programación (ValueError)."""
    pair = DECISION_PAIRS.get(action)
    if pair is None:
        raise ValueError(f"acción desconocida {action!r}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        decisions = list(payload["user_decisions"])
        files = {str(head["key"]) for head in payload["heads"]}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error
    if action == "recover" and key not in files:
        raise ValueError(f"la cabeza {key} no guardó audio: no se puede recuperar")
    if action == "answer" and not choice:
        raise ValueError("una respuesta necesita el candidato elegido")
    decision = {"key": key, "action": action, "at": (at or datetime.now()).isoformat(timespec="seconds")}
    if action == "answer":
        decision.update(choice=choice, instrument=instrument)
    payload["user_decisions"] = [
        previous for previous in decisions
        if not (previous.get("key") == key and DECISION_PAIRS.get(previous.get("action")) == pair)] + [decision]
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)
