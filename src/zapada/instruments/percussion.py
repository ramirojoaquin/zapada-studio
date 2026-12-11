"""Drums and percussion (VIS-16): each hit to its lane and its notation line. Pure logic.

The lanes are the 6 DrumSep stems (kick, snare, toms, hihat, ride, crash). The notes are General MIDI (channel 10).
A translation layer converts the notes of an e-drum that does not follow GM into GM notes before looking up the
piece.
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
    """A kit piece: lane, GM note and position on the percussion staff."""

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
    """Piece that corresponds to a GM note. translation first converts the notes of a non-GM e-drum."""
    note = translation.get(gm_note, gm_note) if translation else gm_note
    for piece in load_pieces():
        if piece.gm_note == note:
            return piece
    return None


def default_piece_for_lane(lane: str) -> DrumPiece:
    """The piece that represents the lane on the staff (the first of the list)."""
    for piece in load_pieces():
        if piece.lane == lane:
            return piece
    raise ValueError(f"no hay piezas para el carril {lane!r}")
