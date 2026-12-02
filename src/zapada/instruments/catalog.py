"""Carga y valida las fichas de src/zapada/instruments/data. Una ficha nueva en un archivo de familia no pide código."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from zapada.instruments.model import FAMILIES, Instrument, InstrumentDataError, parse_instrument

DATA_DIRECTORY = Path(__file__).resolve().parent / "data"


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
    return Catalog(instruments=tuple(instruments))
