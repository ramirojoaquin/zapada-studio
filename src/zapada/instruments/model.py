"""Tipos de la ficha de instrumento y su validación. Lógica pura, sin lectura de archivos."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from zapada.instruments.notes import parse_note

FAMILIES = ("keyboard", "fretted", "bowed", "woodwind", "brass", "harmonica", "percussion", "voice", "generic")
# Transposiciones en semitonos (sonido real menos escrito) que usa el catálogo.
TRANSPOSITION_VALUES = (0, 12, 24, -2, -7, -9, -12, -14, -21)
# Campos de la ficha que llevan datos y necesitan una fuente que los cubra.
COVERABLE_FIELDS = (
    "range", "transposition", "description", "tuning", "strings", "frets", "valves", "slide_positions",
    "harmonic_base", "trigger_base", "holes", "harmonica_kind", "layout", "fingering_table",
)
HARMONICA_KINDS = ("diatonic", "chromatic")
ICON_DIRECTORY = "assets/instruments"
_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


class InstrumentDataError(ValueError):
    """Una ficha o un archivo de datos no cumple el formato. El mensaje dice dónde está el error."""


@dataclass(frozen=True)
class Source:
    """Fuente y licencia de un dato de la ficha. covers dice a qué campos cubre."""

    name: str
    license: str
    url: str
    covers: tuple[str, ...]


@dataclass(frozen=True)
class Tuning:
    """Una afinación: notas sonoras (MIDI) de las cuerdas en el orden de la ficha."""

    name: str
    strings: tuple[int, ...]


@dataclass(frozen=True)
class Instrument:
    """Ficha de instrumento. Rango y cuerdas en altura real; transposition = sonido real menos escrito, en semitonos."""

    id: str
    name: str
    family: str
    description: str
    icon: str
    range_low: int | None
    range_high: int | None
    transposition: int
    tunings: tuple[Tuning, ...]
    frets: int | None
    valves: int | None
    slide_positions: int | None
    harmonic_base: int | None
    trigger_base: int | None
    holes: int | None
    harmonica_kind: str | None
    layout: str | None
    fingering_table: str | None
    musician_review: bool
    sources: tuple[Source, ...]

    @property
    def is_pitched(self) -> bool:
        return self.range_low is not None

    @property
    def strings(self) -> tuple[int, ...]:
        return self.tunings[0].strings if self.tunings else ()


def _fail(context: str, message: str) -> InstrumentDataError:
    return InstrumentDataError(f"{context}: {message}")


def _text(raw: dict, key: str, context: str, required: bool = True) -> str:
    value = raw.get(key)
    if value is None:
        if required:
            raise _fail(context, f"falta el campo {key!r}")
        return ""
    if not isinstance(value, str):
        raise _fail(context, f"{key!r} debe ser texto")
    if required and not value.strip():
        raise _fail(context, f"{key!r} no puede estar vacío")
    return value


def _optional_int(raw: dict, key: str, context: str, minimum: int, maximum: int) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(context, f"{key!r} debe ser un entero")
    if not minimum <= value <= maximum:
        raise _fail(context, f"{key!r} fuera de {minimum} a {maximum}: {value}")
    return value


def _note_number(name: str, context: str) -> int:
    try:
        return parse_note(name)
    except ValueError as error:
        raise _fail(context, str(error)) from error


def _parse_sources(raw: dict, context: str) -> tuple[Source, ...]:
    entries = raw.get("source")
    if not entries:
        raise _fail(context, "falta una fuente con licencia ([[instrument.source]])")
    sources = []
    for entry in entries:
        name = _text(entry, "name", f"{context} fuente")
        license_name = _text(entry, "license", f"{context} fuente {name!r}")
        url = _text(entry, "url", f"{context} fuente {name!r}")
        covers = tuple(entry.get("covers", ()))
        unknown = [field for field in covers if field not in COVERABLE_FIELDS]
        if unknown:
            raise _fail(context, f"la fuente {name!r} cubre campos desconocidos: {unknown}")
        sources.append(Source(name=name, license=license_name, url=url, covers=covers))
    return tuple(sources)


def _parse_tunings(raw: dict, context: str) -> tuple[Tuning, ...]:
    entries = raw.get("tuning", ())
    tunings = []
    for entry in entries:
        name = _text(entry, "name", f"{context} afinación")
        strings = tuple(entry.get("strings", ()))
        if not strings:
            raise _fail(context, f"la afinación {name!r} no tiene cuerdas")
        tunings.append(Tuning(name=name, strings=tuple(_note_number(note, f"{context} {name}") for note in strings)))
    return tuple(tunings)


def _check_coverage(instrument: Instrument, fields_present: set[str], context: str) -> None:
    covered = {field for source in instrument.sources for field in source.covers}
    if "strings" in covered:
        covered.add("tuning")
    missing = sorted(field for field in fields_present if field not in covered)
    if missing:
        raise _fail(context, f"ningún fuente cubre los datos: {missing}")


def _check_family_fields(instrument: Instrument, context: str) -> None:
    family = instrument.family
    if family == "fretted" and (not instrument.tunings or instrument.frets is None):
        raise _fail(context, "un instrumento de cuerdas con trastes necesita strings y frets")
    if family == "bowed" and not instrument.tunings:
        raise _fail(context, "un instrumento de cuerdas frotadas necesita strings")
    if family == "brass" and (instrument.valves is None) == (instrument.slide_positions is None):
        raise _fail(context, "un metal necesita valves o slide_positions, uno de los dos")
    if family == "brass" and instrument.harmonic_base is None:
        raise _fail(context, "un metal necesita harmonic_base (segundo armónico abierto)")
    if instrument.trigger_base is not None and (family != "brass" or instrument.valves is None):
        raise _fail(context, "trigger_base solo va en un metal con pistones (corno doble)")
    if family == "harmonica" and (instrument.holes is None or instrument.harmonica_kind is None
                                  or instrument.layout is None):
        raise _fail(context, "una armónica necesita holes, harmonica_kind y layout")
    if instrument.harmonica_kind is not None and instrument.harmonica_kind not in HARMONICA_KINDS:
        raise _fail(context, f"harmonica_kind debe ser {HARMONICA_KINDS}")
    if instrument.fingering_table is not None and family != "woodwind":
        raise _fail(context, "fingering_table solo va en una madera")


def parse_instrument(raw: dict[str, Any], family: str, source_file: str) -> Instrument:
    """Valida una ficha cruda del TOML y la devuelve como Instrument. Lanza InstrumentDataError con el lugar del
    error."""
    identifier = _text(raw, "id", source_file)
    context = f"{source_file} ficha {identifier!r}"
    if not _ID_PATTERN.match(identifier):
        raise _fail(context, "el id debe ser kebab-case en minúsculas")
    if family not in FAMILIES:
        raise _fail(context, f"familia desconocida: {family!r}")
    raw_family = _text(raw, "family", context)
    if raw_family != family:
        raise _fail(context, f"la familia {raw_family!r} no coincide con el archivo de {family!r}")
    icon = _text(raw, "icon", context)
    if icon != f"{ICON_DIRECTORY}/{identifier}.svg":
        raise _fail(context, f"el ícono debe ser {ICON_DIRECTORY}/{identifier}.svg")
    low_name = raw.get("range_low")
    high_name = raw.get("range_high")
    if (low_name is None) != (high_name is None):
        raise _fail(context, "range_low y range_high van juntos")
    range_low = range_high = None
    if low_name is not None:
        range_low = _note_number(low_name, context)
        range_high = _note_number(high_name, context)
        if range_low > range_high:
            raise _fail(context, "range_low es mayor que range_high")
    transposition = raw.get("transposition", 0)
    if transposition not in TRANSPOSITION_VALUES:
        raise _fail(context, f"transposición no reconocida: {transposition}")
    musician_review = raw.get("musician_review", False)
    if not isinstance(musician_review, bool):
        raise _fail(context, "musician_review debe ser verdadero o falso")
    instrument = Instrument(
        id=identifier,
        name=_text(raw, "name", context),
        family=family,
        description=_text(raw, "description", context, required=False),
        icon=icon,
        range_low=range_low,
        range_high=range_high,
        transposition=transposition,
        tunings=_parse_tunings(raw, context),
        frets=_optional_int(raw, "frets", context, 0, 40),
        valves=_optional_int(raw, "valves", context, 2, 5),
        slide_positions=_optional_int(raw, "slide_positions", context, 7, 7),
        harmonic_base=_note_number(raw["harmonic_base"], context) if "harmonic_base" in raw else None,
        trigger_base=_note_number(raw["trigger_base"], context) if "trigger_base" in raw else None,
        holes=_optional_int(raw, "holes", context, 1, 16),
        harmonica_kind=raw.get("harmonica_kind"),
        layout=raw.get("layout"),
        fingering_table=raw.get("fingering_table"),
        musician_review=musician_review,
        sources=_parse_sources(raw, context),
    )
    _check_family_fields(instrument, context)
    fields_present = {"transposition"}
    if instrument.is_pitched:
        fields_present.add("range")
    if instrument.tunings:
        fields_present.add("strings")
    for field in ("frets", "valves", "slide_positions", "holes", "harmonica_kind", "layout", "fingering_table"):
        if raw.get(field) is not None:
            fields_present.add(field)
    if "harmonic_base" in raw:
        fields_present.add("harmonic_base")
    if "trigger_base" in raw:
        fields_present.add("trigger_base")
    _check_coverage(instrument, fields_present, context)
    return instrument
