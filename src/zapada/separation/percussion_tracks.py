"""The DrumSep tracks of percussion drums and what each one holds (`Transcription/stems/percussion.json`,
docs/formats.md, "Percussion split into tracks"). separate-drums writes it when the curation took the drums for
percussion, and only then: a drum kit keeps its 6 pieces without it. Without Qt.

Each kept track holds the percussion lanes it was named after (`zapada.transcription.percussion_outputs`): 1 lane, 2
that share it, or none ("Unidentified percussion"). The tree, the transcription and the mixer read the lanes a track
holds from `held_lanes`, where a track with none gets an unnamed lane of its own ("percussion-1") for its notes.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.formats import PERCUSSION_TRACKS_VERSION, check_format
from zapada.instruments.percussion_sounds import load_lanes, unknown_lane
from zapada.separation.stems import STEMS_FROM_DRUMS

PERCUSSION_TRACKS_FILE_NAME = "percussion.json"
# The most lanes one track is named after: "Cowbell or agogo and Snare".
MAX_TRACK_LANES = 2

# The steps of separate-drums for percussion (its plan, engines/separation/separate.py); the interface tells a
# percussion run from a drum kit run by them.
PERCUSSION_STEP = "separate-percussion"
NAME_PERCUSSION_STEP = "name-percussion"
# What the `found` subject of separate-drums carries for percussion: one item per kept track, the lanes it was named
# after joined by LANE_SEPARATOR, or UNIDENTIFIED_ITEM for a track named after none.
LANE_SEPARATOR = "+"
UNIDENTIFIED_ITEM = "unidentified"

PercussionTracks = dict[str, tuple[str, ...]]


def write_percussion_tracks(path: Path, tracks: Mapping[str, Sequence[str]]) -> None:
    """Writes the kept tracks in their order (the loudest first), each with the lanes it was named after."""
    write_json_atomically(path, {"version": PERCUSSION_TRACKS_VERSION,
                                 "tracks": [{"track": track, "lanes": list(lanes)} for track, lanes in tracks.items()]})


def read_percussion_tracks(path: Path) -> PercussionTracks:
    """The kept tracks and their lanes; raises CodedError("stems-unreadable") if the file is missing or broken and
    `outdated-format` if it has another version."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        check_format(payload, PERCUSSION_TRACKS_VERSION, path)
        tracks = {str(entry["track"]): tuple(str(lane) for lane in entry["lanes"]) for entry in payload["tracks"]}
        _check_tracks(tracks)
        return tracks
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("stems-unreadable", str(error), path=str(path)) from error


def read_percussion_tracks_or_none(path: Path) -> PercussionTracks | None:
    """The kept tracks if the drums were split as percussion; None if they were not (or the file is broken or of
    another format: the drums split is then outdated or missing, see `zapada.works.pipeline`)."""
    if not path.is_file():
        return None
    try:
        return read_percussion_tracks(path)
    except CodedError:
        return None


def _check_tracks(tracks: PercussionTracks) -> None:
    unknown_tracks = sorted(set(tracks) - set(STEMS_FROM_DRUMS))
    if unknown_tracks:
        raise ValueError(f"tracks DrumSep does not give: {unknown_tracks}")
    known_lanes = {lane.id for lane in load_lanes()}
    for track, lanes in tracks.items():
        if len(lanes) > MAX_TRACK_LANES or not set(lanes) <= known_lanes:
            raise ValueError(f"the lanes of {track} are not up to {MAX_TRACK_LANES} known lanes: {lanes}")


def held_lanes(tracks: PercussionTracks) -> PercussionTracks:
    """The lanes each track's notes go to: the ones it was named after, and for a track named after none an unnamed
    lane of its own, numbered in the order of the tracks ("percussion-1", "percussion-2"...)."""
    held: PercussionTracks = {}
    unnamed = 0
    for track, lanes in tracks.items():
        if not lanes:
            unnamed += 1
            lanes = (unknown_lane(unnamed).id,)
        held[track] = lanes
    return held


def unidentified_count(tracks: PercussionTracks) -> int:
    """How many tracks were named after no lane: with 2 or more, each "Unidentified percussion" carries its number."""
    return sum(1 for lanes in tracks.values() if not lanes)


def found_items(tracks: PercussionTracks) -> list[str]:
    """The `found` subject items of the kept tracks, in the order of `tracks`."""
    return [LANE_SEPARATOR.join(lanes) if lanes else UNIDENTIFIED_ITEM for lanes in tracks.values()]


def tracks_of_found_items(items: Sequence[str]) -> PercussionTracks:
    """The tracks (numbered "1", "2"... in the order of the items) and the lanes of each, from `found_items`."""
    return {str(position): () if item == UNIDENTIFIED_ITEM else tuple(item.split(LANE_SEPARATOR))
            for position, item in enumerate(items, start=1)}
