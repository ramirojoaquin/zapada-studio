"""Batería y percusión (VIS-16): cada golpe a su carril y su línea de notación. Lógica pura.

Los carriles son los 6 stems de DrumSep (kick, snare, toms, hihat, ride, crash). Las notas son General MIDI (canal 10).
Una capa de traducción convierte las notas de un e-drum que no sigue GM a notas GM antes de buscar la pieza.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file

LANES = ("kick", "snare", "toms", "hihat", "ride", "crash")
PIECES_FILE = "percussion_pieces.toml"


@dataclass(frozen=True)
class DrumPiece:
    """Una pieza del kit: carril, nota GM y posición en el pentagrama de percusión."""

    id: str
    name: str
    lane: str
    gm_note: int
    staff_position: int


@lru_cache(maxsize=1)
def load_pieces() -> tuple[DrumPiece, ...]:
    table = read_data_file(PIECES_FILE)
    pieces = tuple(
        DrumPiece(
            id=entry["id"],
            name=entry["name"],
            lane=entry["lane"],
            gm_note=entry["gm_note"],
            staff_position=entry["staff_position"],
        )
        for entry in table["piece"]
    )
    unknown = sorted({piece.lane for piece in pieces} - set(LANES))
    if unknown:
        raise ValueError(f"carriles de batería desconocidos en {PIECES_FILE}: {unknown}")
    return pieces


def piece_for_gm_note(gm_note: int, translation: Mapping[int, int] | None = None) -> DrumPiece | None:
    """Pieza que corresponde a una nota GM. translation convierte primero las notas de un e-drum no GM."""
    note = translation.get(gm_note, gm_note) if translation else gm_note
    for piece in load_pieces():
        if piece.gm_note == note:
            return piece
    return None


def default_piece_for_lane(lane: str) -> DrumPiece:
    """La pieza que representa al carril en el pentagrama (la primera de la lista)."""
    for piece in load_pieces():
        if piece.lane == lane:
            return piece
    raise ValueError(f"no hay piezas para el carril {lane!r}")
