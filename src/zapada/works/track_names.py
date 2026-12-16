"""The names the person gives the tracks of a work, without Qt (docs/formats.md, "work.json", `track_names`).

A track is renamed by its key (the id of its node in the track tree: a stem, a curated unit "other/saxophone", a
percussion track, a line "vocals~2"). The choice is either a catalog instrument (the track takes its name, icon, sound
and viewer) or a name of the person's own, which changes only the text. It lives in work.json, never in the
separation's files, so separating again keeps it while the key still exists; a key the tree no longer has is kept and
does nothing.

The suggestions of the inline editor come from `suggest_instruments`: every instrument of the catalog whose name, in
the interface language, holds the typed text anywhere, regardless of case and accents.
"""
from __future__ import annotations

import logging
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache

from zapada.errors import CodedError
from zapada.instruments.catalog import load_catalog
from zapada.works.work import WorkPaths, read_work_document, update_work_document

logger = logging.getLogger(__name__)

TRACK_NAMES_KEY = "track_names"
NAME_FIELD = "name"
INSTRUMENT_FIELD = "instrument"
# The notation sheets (staff, tablature, roll) read any part but are no instrument a track can be.
NOTATION_FAMILY = "generic"


@dataclass(frozen=True)
class TrackName:
    """What the person called a track: `name` is the text (the English name of the catalog instrument, or the person's
    own text as typed) and `instrument` the catalog id it stands for, None for a name of their own."""

    name: str
    instrument: str | None = None


@cache
def renameable_instruments() -> tuple[tuple[str, str, str], ...]:
    """The catalog instruments a track can be renamed to, as (id, English name, family), in catalog order: every
    family but the notation sheets."""
    return tuple((instrument.id, instrument.name, instrument.family) for instrument in load_catalog().instruments
                 if instrument.family != NOTATION_FAMILY)


def is_renameable_instrument(instrument_id: str) -> bool:
    return any(instrument_id == known for known, _name, _family in renameable_instruments())


def parse_track_names(document: Mapping) -> dict[str, TrackName]:
    """The `track_names` block of a work.json document. An entry without a text name is skipped and an instrument the
    catalog does not know leaves the name as the person's own (both logged): the rest of the work still opens."""
    block = document.get(TRACK_NAMES_KEY)
    if block is None:
        return {}
    if not isinstance(block, dict):
        logger.warning("work.json: %s is not an object, the tracks keep their names", TRACK_NAMES_KEY)
        return {}
    names: dict[str, TrackName] = {}
    for track, entry in block.items():
        name = entry.get(NAME_FIELD) if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.strip():
            logger.warning("work.json: the name of the track %s has no text, it keeps its own", track)
            continue
        instrument = entry.get(INSTRUMENT_FIELD)
        if instrument is not None and not (isinstance(instrument, str) and is_renameable_instrument(instrument)):
            logger.warning("work.json: the track %s names an unknown instrument %r, only its text is kept", track,
                           instrument)
            instrument = None
        names[str(track)] = TrackName(name.strip(), instrument)
    return names


def read_track_names(paths: WorkPaths) -> dict[str, TrackName]:
    """The names the person gave the tracks of the work; none when work.json is missing. An unreadable work.json is
    logged and leaves every track with its own name (opening the work reports that file's error)."""
    try:
        return parse_track_names(read_work_document(paths))
    except CodedError as error:
        logger.error("Could not read the track names of %s: %s", paths.root, error)
        return {}


def record_track_name(paths: WorkPaths, track: str, name: TrackName | None) -> None:
    """Saves the name of a track in work.json, or with None gives it back its own name (the block goes away when it is
    left empty). Raises CodedError if the work has no readable work.json."""
    def apply(document: dict) -> None:
        block = document.get(TRACK_NAMES_KEY)
        names = dict(block) if isinstance(block, dict) else {}
        if name is None:
            names.pop(track, None)
        else:
            names[track] = {NAME_FIELD: name.name, INSTRUMENT_FIELD: name.instrument}
        if names:
            document[TRACK_NAMES_KEY] = names
        else:
            document.pop(TRACK_NAMES_KEY, None)
    update_work_document(paths, apply)


def folded(text: str) -> str:
    """Lowercase without accents or extra spaces: "violin" finds "Violín", "CONGA" finds "congas"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(character for character in decomposed if not unicodedata.combining(character)).split())


def suggest_instruments(query: str, names: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """The ids of the instruments whose shown name (`names`: id and name in the interface language) holds the typed
    text anywhere, regardless of case and accents: first those whose name starts with it, then those with a word that
    does, then the rest, each group in alphabetical order. Empty for an empty text."""
    wanted = folded(query)
    if not wanted:
        return ()
    ranked = []
    for instrument_id, name in names:
        shown = folded(name)
        position = shown.find(wanted)
        if position < 0:
            continue
        rank = 0 if position == 0 else 1 if f" {wanted}" in f" {shown}" else 2
        ranked.append((rank, shown, instrument_id))
    return tuple(instrument_id for _rank, _shown, instrument_id in sorted(ranked))


def exact_instrument(text: str, names: Sequence[tuple[str, str]]) -> str | None:
    """The instrument whose shown name is the typed text, regardless of case and accents (typing "congas" whole is
    choosing it); None when no name is that text."""
    wanted = folded(text)
    return next((instrument_id for instrument_id, name in names if folded(name) == wanted), None) if wanted else None
