"""How the percussion of a work is written in an exported score. Pure logic over `data/percussion_notation.toml` and
`data/percussion_sounds.toml`, without music21.

A percussion part becomes one or more staves:

- a drum kit part: the drum set staff (5 lines), every sound with a drum set place (bass drum, snare, toms, hi-hat,
  ride, crash) on its line or space of the common drum set legend and with its notehead (x for the cymbals and the
  hi-hat);
- every other instrument, and every instrument of a percussion set that is not a drum kit (the separated percussion
  of a Latin band: snare, kick, shakers, congas...), on a 1-line staff of its own, one per row of the percussion
  viewer and the track list, in their order: a single sound on the line, and the high drum of a pair above the line
  and the low one below.

Each note also carries the General MIDI key that plays it (`playback_note`) and its instrument's MusicXML standard
sound, so a notation program loads the right sound for every stroke.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file
from zapada.instruments.model import InstrumentDataError
from zapada.instruments.percussion_sounds import (
    PercussionLane,
    lane_of_note,
    lane_order,
    load_lanes,
    load_sounds,
    playback_note,
    sound_of_note,
)

NOTATION_FILE = "percussion_notation.toml"
KIT_STAFF = "drum-set"
KIT_SOUND = "drum.group.set"
UNKNOWN_LANE_SOUND = "drum.group"
STAFF_BOTTOM_STEP = 4 * 7 + 2  # E4, the bottom line of a 5-line staff, in diatonic steps from C0
LINE_POSITION = 0  # a 1-line staff: its line is where the bottom line of a 5-line staff would be (E4)
ABOVE_LINE_POSITION = 1
BELOW_LINE_POSITION = -1
STEP_NAMES = "CDEFGAB"
NORMAL_NOTEHEAD = "normal"


@dataclass(frozen=True)
class KitPosition:
    note: int
    position: int
    notehead: str


@dataclass(frozen=True)
class LaneNotation:
    lane: str
    sound: str
    notehead: str


@dataclass(frozen=True)
class PercussionStroke:
    """A sound as written: its staff (KIT_STAFF or a lane id), its instrument within the staff (the note itself), its
    place (diatonic steps from the bottom line), its notehead, the General MIDI key that plays it and the MusicXML
    sound of its instrument."""

    staff: str
    note: int
    position: int
    notehead: str
    playback_note: int
    sound: str

    @property
    def display_step(self) -> str:
        return STEP_NAMES[(STAFF_BOTTOM_STEP + self.position) % 7]

    @property
    def display_octave(self) -> int:
        return (STAFF_BOTTOM_STEP + self.position) // 7


@dataclass(frozen=True)
class PercussionStaff:
    """A staff of a percussion part: KIT_STAFF or a lane id, its English name, its lines and its strokes."""

    id: str
    name: str
    lines: int
    strokes: tuple[PercussionStroke, ...]


@lru_cache(maxsize=1)
def load_kit_positions() -> dict[int, KitPosition]:
    table = read_data_file(NOTATION_FILE)
    return {entry["note"]: KitPosition(entry["note"], entry["position"], entry.get("notehead", NORMAL_NOTEHEAD))
            for entry in table["kit"]}


@lru_cache(maxsize=1)
def load_lane_notations() -> dict[str, LaneNotation]:
    table = read_data_file(NOTATION_FILE)
    notations = {entry["id"]: LaneNotation(entry["id"], entry["sound"], entry.get("notehead", NORMAL_NOTEHEAD))
                 for entry in table["lane"]}
    unknown = sorted(set(notations) - {lane.id for lane in load_lanes()})
    if unknown:
        raise InstrumentDataError(f"{NOTATION_FILE}: lanes that percussion_sounds.toml does not have: {unknown}")
    return notations


def lane_sound(lane_id: str) -> str:
    notation = load_lane_notations().get(lane_id)
    return notation.sound if notation is not None else UNKNOWN_LANE_SOUND


def kit_lane_ids() -> frozenset[str]:
    """The lanes written on the drum set staff."""
    return frozenset(lane.id for lane in load_lanes() if lane.kit_lane)


def lane_drum_count(lane_id: str) -> int:
    """How many drums of the lane the table tells apart (2 for bongos, congas and timbales)."""
    return max((sound.drum for sound in load_sounds() if sound.lane == lane_id), default=0) or 1


def stroke_for(note: int, is_drum_kit: bool = False) -> PercussionStroke | None:
    """How a note is written; None if it is no percussion sound the app knows. A drum kit part (`is_drum_kit`) writes
    every sound that has a drum set place on the drum set staff; any other part writes each instrument on its own
    staff."""
    lane = lane_of_note(note)
    kit = load_kit_positions().get(note)
    if kit is not None and is_drum_kit:
        sound = lane_sound(lane.id) if lane is not None else KIT_SOUND
        return PercussionStroke(KIT_STAFF, note, kit.position, kit.notehead, playback_note(note), sound)
    if lane is None:
        return None
    notation = load_lane_notations().get(lane.id)
    notehead = notation.notehead if notation is not None else NORMAL_NOTEHEAD
    known_sound = sound_of_note(note)
    position = LINE_POSITION
    if known_sound is not None and known_sound.lane == lane.id and lane_drum_count(lane.id) > 1:
        position = ABOVE_LINE_POSITION if known_sound.drum <= 1 else BELOW_LINE_POSITION
    return PercussionStroke(lane.id, note, position, notehead, playback_note(note), lane_sound(lane.id))


def lane_by_id(lane_id: str) -> PercussionLane | None:
    return next((lane for lane in load_lanes() if lane.id == lane_id), None)


def percussion_staves(notes: list[int], is_drum_kit: bool = False) -> list[PercussionStaff]:
    """The staves the notes of a percussion part need: the drum set staff first (a drum kit part), then one 1-line staff
    per instrument, top to bottom as the percussion viewer orders them. Notes the app does not know are left out."""
    strokes: dict[str, dict[int, PercussionStroke]] = {}
    for note in sorted(set(notes)):
        stroke = stroke_for(note, is_drum_kit)
        if stroke is not None:
            strokes.setdefault(stroke.staff, {})[note] = stroke
    staves = []
    if KIT_STAFF in strokes:
        staves.append(PercussionStaff(KIT_STAFF, "Drum set", 5, tuple(strokes.pop(KIT_STAFF).values())))
    lanes = sorted((lane_of_note(next(iter(group))) for group in strokes.values()), key=lane_order)
    staves.extend(PercussionStaff(lane.id, lane.name, 1, tuple(strokes[lane.id].values())) for lane in lanes)
    return staves
