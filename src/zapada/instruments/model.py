"""Types of the instrument sheet and its validation. Pure logic, no file reading."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from zapada.instruments.notes import parse_note

FAMILIES = ("keyboard", "fretted", "bowed", "woodwind", "brass", "harmonica", "percussion", "voice", "generic")
# Transpositions in semitones (real sound minus written) the catalog uses.
TRANSPOSITION_VALUES = (0, 12, 24, 3, -2, -3, -5, -7, -9, -12, -14, -21)
# Fields of the sheet that carry data and need a source that covers them.
COVERABLE_FIELDS = (
    "range", "transposition", "description", "tuning", "strings", "frets", "valves", "slide_positions",
    "harmonic_base", "trigger_base", "holes", "harmonica_kind", "layout", "fingering_table",
)
HARMONICA_KINDS = ("diatonic", "chromatic")
ICON_DIRECTORY = "assets/instruments"
# The sheets that can glide from one note to another without a new attack (a glissando, a portamento, a slide), whose
# transcription keeps the pitch curve and marks its glides (zapada.transcription.glides): every bowed string and voice,
# the slide trombones (`slide_positions`), the clarinets (the glissando of the clarinet), the saxophones (their scoops
# and falls), the fretless bass and the diatonic harmonica (its bends). Never the keyboards (bandoneon and accordions
# included), the fretted strings, the other winds and brass or the percussion.
GLIDING_FAMILIES = ("bowed", "voice")
GLIDING_INSTRUMENTS = ("clarinet-bb", "clarinet-a", "clarinet-eb", "bass-clarinet", "soprano-sax", "alto-sax",
                       "tenor-sax", "baritone-sax", "fretless-bass", "diatonic-harmonica")
_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


class InstrumentDataError(ValueError):
    """A sheet or a data file does not meet the format. The message says where the error is."""


@dataclass(frozen=True)
class Source:
    """Source and license of a sheet's data. covers says which fields it covers."""

    name: str
    license: str
    url: str
    covers: tuple[str, ...]


@dataclass(frozen=True)
class Tuning:
    """A tuning: sounding notes (MIDI) of the strings in sheet order."""

    name: str
    strings: tuple[int, ...]


@dataclass(frozen=True)
class Instrument:
    """Instrument sheet. Range and strings at real pitch; transposition = real sound minus written, in semitones."""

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

    @property
    def can_glide(self) -> bool:
        """Whether it can glide from one note to another (GLIDING_FAMILIES, GLIDING_INSTRUMENTS, a slide)."""
        return (self.family in GLIDING_FAMILIES or self.id in GLIDING_INSTRUMENTS
                or self.slide_positions is not None)


def _fail(context: str, message: str) -> InstrumentDataError:
    return InstrumentDataError(f"{context}: {message}")


def _text(raw: dict, key: str, context: str, required: bool = True) -> str:
    value = raw.get(key)
    if value is None:
        if required:
            raise _fail(context, f"the field {key!r} is missing")
        return ""
    if not isinstance(value, str):
        raise _fail(context, f"{key!r} must be text")
    if required and not value.strip():
        raise _fail(context, f"{key!r} cannot be empty")
    return value


def _optional_int(raw: dict, key: str, context: str, minimum: int, maximum: int) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(context, f"{key!r} must be an integer")
    if not minimum <= value <= maximum:
        raise _fail(context, f"{key!r} outside {minimum} to {maximum}: {value}")
    return value


def _note_number(name: str, context: str) -> int:
    try:
        return parse_note(name)
    except ValueError as error:
        raise _fail(context, str(error)) from error


def _parse_sources(raw: dict, context: str) -> tuple[Source, ...]:
    entries = raw.get("source")
    if not entries:
        raise _fail(context, "a source with a license is missing ([[instrument.source]])")
    sources = []
    for entry in entries:
        name = _text(entry, "name", f"{context} fuente")
        license_name = _text(entry, "license", f"{context} fuente {name!r}")
        url = _text(entry, "url", f"{context} fuente {name!r}")
        covers = tuple(entry.get("covers", ()))
        unknown = [field for field in covers if field not in COVERABLE_FIELDS]
        if unknown:
            raise _fail(context, f"the source {name!r} covers unknown fields: {unknown}")
        sources.append(Source(name=name, license=license_name, url=url, covers=covers))
    return tuple(sources)


def _parse_tunings(raw: dict, context: str) -> tuple[Tuning, ...]:
    entries = raw.get("tuning", ())
    tunings = []
    for entry in entries:
        name = _text(entry, "name", f"{context} tuning")
        strings = tuple(entry.get("strings", ()))
        if not strings:
            raise _fail(context, f"the tuning {name!r} has no strings")
        tunings.append(Tuning(name=name, strings=tuple(_note_number(note, f"{context} {name}") for note in strings)))
    return tuple(tunings)


def _check_coverage(instrument: Instrument, fields_present: set[str], context: str) -> None:
    covered = {field for source in instrument.sources for field in source.covers}
    if "strings" in covered:
        covered.add("tuning")
    missing = sorted(field for field in fields_present if field not in covered)
    if missing:
        raise _fail(context, f"no source covers the data: {missing}")


def _check_family_fields(instrument: Instrument, context: str) -> None:
    family = instrument.family
    if family == "fretted" and (not instrument.tunings or instrument.frets is None):
        raise _fail(context, "a fretted string instrument needs strings and frets")
    if family == "bowed" and not instrument.tunings:
        raise _fail(context, "a bowed string instrument needs strings")
    if family == "brass" and (instrument.valves is None) == (instrument.slide_positions is None):
        raise _fail(context, "a brass instrument needs valves or slide_positions, one of the two")
    if family == "brass" and instrument.harmonic_base is None:
        raise _fail(context, "a brass instrument needs harmonic_base (second open harmonic)")
    if instrument.trigger_base is not None and (family != "brass" or instrument.valves is None):
        raise _fail(context, "trigger_base only goes in a valved brass instrument (double horn)")
    if family == "harmonica" and (instrument.holes is None or instrument.harmonica_kind is None
                                  or instrument.layout is None):
        raise _fail(context, "a harmonica needs holes, harmonica_kind and layout")
    if instrument.harmonica_kind is not None and instrument.harmonica_kind not in HARMONICA_KINDS:
        raise _fail(context, f"harmonica_kind must be one of {HARMONICA_KINDS}")
    if instrument.fingering_table is not None and family != "woodwind":
        raise _fail(context, "fingering_table only goes in a woodwind")


def parse_instrument(raw: dict[str, Any], family: str, source_file: str) -> Instrument:
    """Validates a raw sheet from the TOML and returns it as an Instrument. Raises InstrumentDataError with the
    location of the error."""
    identifier = _text(raw, "id", source_file)
    context = f"{source_file} entry {identifier!r}"
    if not _ID_PATTERN.match(identifier):
        raise _fail(context, "the id must be lowercase kebab-case")
    if family not in FAMILIES:
        raise _fail(context, f"unknown family: {family!r}")
    raw_family = _text(raw, "family", context)
    if raw_family != family:
        raise _fail(context, f"the family {raw_family!r} does not match the file of {family!r}")
    icon = _text(raw, "icon", context)
    if icon != f"{ICON_DIRECTORY}/{identifier}.svg":
        raise _fail(context, f"the icon must be {ICON_DIRECTORY}/{identifier}.svg")
    low_name = raw.get("range_low")
    high_name = raw.get("range_high")
    if (low_name is None) != (high_name is None):
        raise _fail(context, "range_low y range_high van juntos")
    range_low = range_high = None
    if low_name is not None:
        range_low = _note_number(low_name, context)
        range_high = _note_number(high_name, context)
        if range_low > range_high:
            raise _fail(context, "range_low is higher than range_high")
    transposition = raw.get("transposition", 0)
    if transposition not in TRANSPOSITION_VALUES:
        raise _fail(context, f"unknown transposition: {transposition}")
    musician_review = raw.get("musician_review", False)
    if not isinstance(musician_review, bool):
        raise _fail(context, "musician_review must be true or false")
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
