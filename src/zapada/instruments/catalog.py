"""Carga y valida las fichas de src/zapada/instruments/data. Una ficha nueva en un archivo de familia no pide código."""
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
    """No hay ficha con ese id."""


@dataclass(frozen=True)
class Catalog:
    """Todas las fichas validadas, en el orden de los archivos de familia."""

    instruments: tuple[Instrument, ...]

    def get(self, instrument_id: str) -> Instrument:
        for instrument in self.instruments:
            if instrument.id == instrument_id:
                return instrument
        raise InstrumentNotFoundError(f"no hay ficha de instrumento con id {instrument_id!r}")

    def by_family(self, family: str) -> tuple[Instrument, ...]:
        return tuple(instrument for instrument in self.instruments if instrument.family == family)


def read_data_file(relative_name: str, data_directory: Path = DATA_DIRECTORY) -> dict:
    """Lee un archivo TOML de datos (tablas de piezas, disposiciones) y lanza InstrumentDataError si está roto."""
    path = data_directory / relative_name
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise InstrumentDataError(f"{path}: TOML inválido: {error}") from error


@lru_cache(maxsize=32)
def load_fingering_table(table_id: str, data_directory: Path = DATA_DIRECTORY) -> FingeringTable:
    """Lee data/fingerings/<table_id>.toml (y la tabla que extiende) y la devuelve validada."""
    raw = read_data_file(f"{FINGERING_DIRECTORY}/{table_id}.toml", data_directory)
    parent_id = raw.get("extends")
    parent_raw = None
    if parent_id is not None:
        parent_raw = read_data_file(f"{FINGERING_DIRECTORY}/{parent_id}.toml", data_directory)
        if parent_raw.get("extends") is not None:
            raise InstrumentDataError(f"{FINGERING_DIRECTORY}/{table_id}.toml: la tabla madre no puede extender otra")
    return parse_fingering_table(table_id, raw, parent_raw)


def _check_fingering_table(instrument: Instrument, data_directory: Path) -> None:
    """La tabla existe, es válida y su rango escrito entra en el rango escrito del instrumento."""
    try:
        table = load_fingering_table(instrument.fingering_table, data_directory)
    except FileNotFoundError as error:
        message = f"ficha {instrument.id!r}: no existe la tabla {instrument.fingering_table!r}"
        raise InstrumentDataError(message) from error
    written_low = instrument.range_low - instrument.transposition
    written_high = instrument.range_high - instrument.transposition
    if not written_low <= table.low <= table.high <= written_high:
        raise InstrumentDataError(
            f"ficha {instrument.id!r}: la tabla {table.id!r} se sale del rango escrito del instrumento"
        )


def _load_family(family: str, data_directory: Path) -> tuple[Instrument, ...]:
    relative_name = f"{family}.toml"
    table = read_data_file(relative_name, data_directory)
    entries = table.get("instrument", [])
    if not entries:
        raise InstrumentDataError(f"{relative_name}: la familia {family!r} no tiene fichas")
    return tuple(parse_instrument(entry, family, relative_name) for entry in entries)


@lru_cache(maxsize=4)
def load_catalog(data_directory: Path = DATA_DIRECTORY) -> Catalog:
    """Lee las fichas de todas las familias, comprueba ids únicos y devuelve el catálogo."""
    instruments: list[Instrument] = []
    for family in FAMILIES:
        instruments.extend(_load_family(family, data_directory))
    identifiers = [instrument.id for instrument in instruments]
    duplicated = sorted({identifier for identifier in identifiers if identifiers.count(identifier) > 1})
    if duplicated:
        raise InstrumentDataError(f"ids de instrumento repetidos: {duplicated}")
    for instrument in instruments:
        if instrument.fingering_table is not None:
            _check_fingering_table(instrument, data_directory)
    return Catalog(instruments=tuple(instruments))
