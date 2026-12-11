"""Tablas de digitación de maderas (data/fingerings/<id>.toml): diagrama de llaves y digitación nota por nota.

Lógica pura: recibe el TOML ya leído (y el de la tabla que extiende, si la hay) y devuelve una tabla validada. Las notas
son escritas (lo que lee el músico); la ficha del instrumento dice la transposición. El formato está en
docs/instruments.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from zapada.instruments.model import InstrumentDataError
from zapada.instruments.notes import format_note, parse_note


@dataclass(frozen=True)
class DiagramKey:
    """Llave, agujero o palanca del diagrama: id, nombre visible y posición dibujada (x a lo ancho, y a lo largo)."""

    id: str
    name: str
    x: float
    y: float


@dataclass(frozen=True)
class WoodwindFingering:
    """Una digitación de una nota escrita. keys: llaves apretadas o agujeros tapados; half: agujeros a medio tapar.

    register cuenta el registro (1 = fundamental); is_alternate marca las alternas; doubt, si no está vacío, dice por
    qué la digitación queda en duda hasta que la revise un músico.
    """

    written_midi: int
    keys: frozenset[str]
    half: frozenset[str]
    register: int
    is_alternate: bool
    label: str
    doubt: str

    @property
    def is_doubtful(self) -> bool:
        return bool(self.doubt)


@dataclass(frozen=True)
class FingeringTable:
    """Tabla validada: cubre cada semitono escrito de low a high con una digitación principal y sus alternas."""

    id: str
    name: str
    low: int
    high: int
    register_keys: tuple[str, ...]
    keys: tuple[DiagramKey, ...]
    fingerings: tuple[WoodwindFingering, ...]

    def fingerings_for(self, written_midi: int) -> tuple[WoodwindFingering, ...]:
        """Digitaciones de la nota escrita, la principal primero. Vacío fuera de la tabla."""
        options = [fingering for fingering in self.fingerings if fingering.written_midi == written_midi]
        return tuple(sorted(options, key=lambda fingering: fingering.is_alternate))

    def primary(self, written_midi: int) -> WoodwindFingering:
        options = self.fingerings_for(written_midi)
        if not options:
            raise ValueError(f"la tabla {self.id!r} no tiene la nota escrita {format_note(written_midi)}")
        return options[0]

    @property
    def key_ids(self) -> frozenset[str]:
        return frozenset(key.id for key in self.keys)


def _fail(context: str, message: str) -> InstrumentDataError:
    return InstrumentDataError(f"{context}: {message}")


def _parse_key(raw: dict, context: str) -> DiagramKey:
    identifier = raw.get("id")
    name = raw.get("name")
    x, y = raw.get("x"), raw.get("y")
    if not isinstance(identifier, str) or not identifier or not isinstance(name, str) or not name:
        raise _fail(context, f"cada [[key]] necesita id y name: {raw!r}")
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in (x, y)):
        raise _fail(context, f"la llave {identifier!r} necesita x e y numéricos")
    return DiagramKey(id=identifier, name=name, x=float(x), y=float(y))


def _parse_fingering(raw: dict, context: str) -> WoodwindFingering:
    note = raw.get("note")
    try:
        written_midi = parse_note(note)
    except (TypeError, ValueError) as error:
        raise _fail(context, f"nota de digitación no válida: {note!r}") from error
    register = raw.get("register")
    if isinstance(register, bool) or not isinstance(register, int) or register < 1:
        raise _fail(context, f"{note}: register debe ser un entero desde 1")
    keys = raw.get("keys", [])
    half = raw.get("half", [])
    if not isinstance(keys, list) or not isinstance(half, list):
        raise _fail(context, f"{note}: keys y half son listas de ids")
    if len(set(keys)) != len(keys) or len(set(half)) != len(half) or set(keys) & set(half):
        raise _fail(context, f"{note}: una llave repetida o tapada y a medio tapar a la vez")
    return WoodwindFingering(
        written_midi=written_midi,
        keys=frozenset(keys),
        half=frozenset(half),
        register=register,
        is_alternate=bool(raw.get("alternate", False)),
        label=str(raw.get("label", "")),
        doubt=str(raw.get("doubt", "")),
    )


def parse_fingering_table(table_id: str, raw: dict[str, Any],
                          parent_raw: dict[str, Any] | None = None) -> FingeringTable:
    """Valida la tabla. Con parent_raw (la tabla de `extends`) hereda sus llaves y digitaciones: drop_keys quita llaves
    del diagrama y una nota escrita en la tabla hija reemplaza todas las digitaciones de esa nota en la madre."""
    context = f"fingerings/{table_id}.toml"
    if (raw.get("extends") is None) != (parent_raw is None):
        raise _fail(context, "extends y la tabla madre van juntos")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise _fail(context, "falta name")
    try:
        low, high = parse_note(raw["low"]), parse_note(raw["high"])
    except (KeyError, TypeError, ValueError) as error:
        raise _fail(context, "low y high deben ser notas escritas") from error
    if low > high:
        raise _fail(context, "low es mayor que high")
    parent_keys = [_parse_key(entry, context) for entry in (parent_raw or {}).get("key", [])]
    dropped = set(raw.get("drop_keys", []))
    unknown_dropped = dropped - {key.id for key in parent_keys}
    if unknown_dropped:
        raise _fail(context, f"drop_keys nombra llaves que la tabla madre no tiene: {sorted(unknown_dropped)}")
    keys = [key for key in parent_keys if key.id not in dropped] + [_parse_key(entry, context)
                                                                    for entry in raw.get("key", [])]
    key_ids = [key.id for key in keys]
    if len(set(key_ids)) != len(key_ids):
        raise _fail(context, f"ids de llave repetidos: {sorted({key for key in key_ids if key_ids.count(key) > 1})}")
    own = [_parse_fingering(entry, context) for entry in raw.get("fingering", [])]
    own_notes = {fingering.written_midi for fingering in own}
    inherited = [_parse_fingering(entry, context) for entry in (parent_raw or {}).get("fingering", [])]
    fingerings = [
        fingering for fingering in inherited if fingering.written_midi not in own_notes and low
        <= fingering.written_midi <= high
    ] + own
    register_keys = tuple(raw.get("register_keys", (parent_raw or {}).get("register_keys", [])))
    _check_table(context, low, high, set(key_ids), register_keys, fingerings)
    return FingeringTable(
        id=table_id,
        name=name,
        low=low,
        high=high,
        register_keys=register_keys,
        keys=tuple(keys),
        fingerings=tuple(sorted(fingerings, key=lambda fingering: (fingering.written_midi, fingering.is_alternate))),
    )


def _check_table(
    context: str,
    low: int,
    high: int,
    key_ids: set[str],
    register_keys: tuple[str, ...],
    fingerings: list[WoodwindFingering],
) -> None:
    missing_register_keys = set(register_keys) - key_ids
    if missing_register_keys:
        raise _fail(context, f"register_keys no está en el diagrama: {sorted(missing_register_keys)}")
    for fingering in fingerings:
        note = format_note(fingering.written_midi)
        if not low <= fingering.written_midi <= high:
            raise _fail(context, f"{note} está fuera del rango de la tabla")
        unknown = (fingering.keys | fingering.half) - key_ids
        if unknown:
            raise _fail(context, f"{note} usa llaves que no están en el diagrama: {sorted(unknown)}")
    for written_midi in range(low, high + 1):
        primaries = [
            fingering for fingering in fingerings
            if fingering.written_midi == written_midi and not fingering.is_alternate
        ]
        if len(primaries) != 1:
            raise _fail(context,
                        f"{format_note(written_midi)} necesita una digitación principal, tiene {len(primaries)}")
