"""Loads and validates the sheets in src/zapada/instruments/data. A new sheet in a family file needs no code."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from zapada.instruments.fingering_tables import FingeringTable, parse_fingering_table
from zapada.instruments.model import FAMILIES, Instrument, InstrumentDataError, parse_instrument

DATA_DIRECTORY = Path(__file__).resolve().parent / "data"
FINGERING_DIRECTORY = "fingerings"


class InstrumentNotFoundError(KeyError):
    """There is no sheet with that id."""


@dataclass(frozen=True)
class Catalog:
    """All the validated sheets, in the order of the family files."""

    instruments: tuple[Instrument, ...]

    def get(self, instrument_id: str) -> Instrument:
        for instrument in self.instruments:
            if instrument.id == instrument_id:
                return instrument
        raise InstrumentNotFoundError(f"no instrument entry with id {instrument_id!r}")

    def by_family(self, family: str) -> tuple[Instrument, ...]:
        return tuple(instrument for instrument in self.instruments if instrument.family == family)


def read_data_file(relative_name: str, data_directory: Path = DATA_DIRECTORY) -> dict:
    """Reads a TOML data file (piece tables, layouts) and raises InstrumentDataError if it is broken."""
    path = data_directory / relative_name
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise InstrumentDataError(f"{path}: invalid TOML: {error}") from error


@lru_cache(maxsize=32)
def load_fingering_table(table_id: str, data_directory: Path = DATA_DIRECTORY) -> FingeringTable:
    """Reads data/fingerings/<table_id>.toml (and the table it extends) and returns it validated."""
    raw = read_data_file(f"{FINGERING_DIRECTORY}/{table_id}.toml", data_directory)
    parent_id = raw.get("extends")
    parent_raw = None
    if parent_id is not None:
        parent_raw = read_data_file(f"{FINGERING_DIRECTORY}/{parent_id}.toml", data_directory)
        if parent_raw.get("extends") is not None:
            raise InstrumentDataError(
                f"{FINGERING_DIRECTORY}/{table_id}.toml: a parent table cannot extend another one")
    return parse_fingering_table(table_id, raw, parent_raw)


def _check_fingering_table(instrument: Instrument, data_directory: Path) -> None:
    """The table exists, is valid and its written range fits within the instrument's written range."""
    try:
        table = load_fingering_table(instrument.fingering_table, data_directory)
    except FileNotFoundError as error:
        message = f"entry {instrument.id!r}: the table {instrument.fingering_table!r} does not exist"
        raise InstrumentDataError(message) from error
    written_low = instrument.range_low - instrument.transposition
    written_high = instrument.range_high - instrument.transposition
    if not written_low <= table.low <= table.high <= written_high:
        raise InstrumentDataError(
            f"entry {instrument.id!r}: the table {table.id!r} goes beyond the written range of the instrument"
        )


def _load_family(family: str, data_directory: Path) -> tuple[Instrument, ...]:
    relative_name = f"{family}.toml"
    table = read_data_file(relative_name, data_directory)
    entries = table.get("instrument", [])
    if not entries:
        raise InstrumentDataError(f"{relative_name}: the family {family!r} has no entries")
    return tuple(parse_instrument(entry, family, relative_name) for entry in entries)


@lru_cache(maxsize=4)
def load_catalog(data_directory: Path = DATA_DIRECTORY) -> Catalog:
    """Reads the sheets of all the families, checks unique ids and returns the catalog."""
    instruments: list[Instrument] = []
    for family in FAMILIES:
        instruments.extend(_load_family(family, data_directory))
    identifiers = [instrument.id for instrument in instruments]
    duplicated = sorted({identifier for identifier in identifiers if identifiers.count(identifier) > 1})
    if duplicated:
        raise InstrumentDataError(f"repeated instrument ids: {duplicated}")
    for instrument in instruments:
        if instrument.fingering_table is not None:
            _check_fingering_table(instrument, data_directory)
    return Catalog(instruments=tuple(instruments))
