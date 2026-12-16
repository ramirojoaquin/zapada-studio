"""Percussion beyond the drum kit: the lanes (instruments) and the sounds the percussion transcription names, with the
MIDI note of each one. Pure logic over `data/percussion_sounds.toml`.

A note says its lane by itself: the General MIDI percussion notes and the Zapada extension (88 to 94) belong to one
sound of the table, 96 to 107 are the lanes of sounds no class names ("Percussion 1" to "Percussion 12") and 108 and up
the lanes of a family of alike instruments ("Cowbell or agogo"). So the
notes of a percussion part need nothing else to be drawn per lane or exported to MIDI.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from zapada.instruments.catalog import read_data_file
from zapada.instruments.model import InstrumentDataError

SOUNDS_FILE = "percussion_sounds.toml"
UNKNOWN_FIRST_NOTE = 96
UNKNOWN_LANE_COUNT = 12
UNKNOWN_LANE_PREFIX = "percussion-"
# What an unnamed lane sounds like in the app (a General MIDI synthesizer has nothing at 96 to 107): neutral sounds,
# one per lane, so 2 lanes do not sound the same.
UNKNOWN_PLAYBACK_NOTES = (75, 37, 76, 56, 54, 39, 77, 70, 67, 60, 68, 61)


@dataclass(frozen=True)
class PercussionLane:
    """An instrument of the percussion viewer: its id, its name in English (the interface translates it) and its lane in
    the drum kit, if it has one."""

    id: str
    name: str
    kit_lane: str = ""

    @property
    def is_unknown(self) -> bool:
        return self.id.startswith(UNKNOWN_LANE_PREFIX)

    @property
    def number(self) -> int:
        """The number of an unnamed lane (1 for "Percussion 1"); 0 for a named one."""
        return int(self.id.removeprefix(UNKNOWN_LANE_PREFIX)) if self.is_unknown else 0


@dataclass(frozen=True)
class PercussionStroke(PercussionLane):
    """A row of the percussion viewer in instrument mode: one distinct stroke of an instrument (its sound with its
    articulation and its drum). `id` is the sound's class (or the lane's id for a note of a family or of an unnamed
    lane) and `name` the English name of its lane; `lane_id` is the instrument's lane."""

    lane_id: str = ""
    articulation: str = ""
    drum: int = 0


@dataclass(frozen=True)
class PercussionSound:
    """A sound: the classifier class that names it, its lane, how it is played, which drum of the lane it is (1 the
    highest; 0 if the lane has a single one) and its MIDI note, with the General MIDI note that plays it in the app."""

    class_name: str
    lane: str
    articulation: str
    drum: int
    gm_note: int
    playback_note: int


@dataclass(frozen=True)
class PercussionFamily:
    """Instruments that sound alike (their classes): the lane of a group the transcription is sure is one of them but
    not which, with its note and the General MIDI note that plays it in the app."""

    id: str
    classes: tuple[str, ...]
    gm_note: int
    playback_note: int


@lru_cache(maxsize=1)
def load_lanes() -> tuple[PercussionLane, ...]:
    table = read_data_file(SOUNDS_FILE)
    return tuple(PercussionLane(entry["id"], entry["name"], entry.get("kit_lane", "")) for entry in table["lane"])


@lru_cache(maxsize=1)
def load_sounds() -> tuple[PercussionSound, ...]:
    table = read_data_file(SOUNDS_FILE)
    sounds = tuple(PercussionSound(entry["class"], entry["lane"], entry.get("articulation", ""), entry.get("drum", 0),
                                   entry["gm_note"], entry.get("playback_note", entry["gm_note"]))
                   for entry in table["sound"])
    lanes = {lane.id for lane in load_lanes()}
    unknown = sorted({sound.lane for sound in sounds} - lanes)
    if unknown:
        raise InstrumentDataError(f"{SOUNDS_FILE}: sounds of unknown lanes: {unknown}")
    if any(UNKNOWN_FIRST_NOTE <= sound.gm_note < UNKNOWN_FIRST_NOTE + UNKNOWN_LANE_COUNT for sound in sounds):
        raise InstrumentDataError(f"{SOUNDS_FILE}: notes {UNKNOWN_FIRST_NOTE} and up belong to the unnamed lanes")
    return sounds


@lru_cache(maxsize=1)
def load_families() -> tuple[PercussionFamily, ...]:
    table = read_data_file(SOUNDS_FILE)
    families = tuple(PercussionFamily(entry["id"], tuple(entry["classes"]), entry["gm_note"], entry["playback_note"])
                     for entry in table.get("family", []))
    lanes = {lane.id for lane in load_lanes()}
    classes = set(sound_classes())
    taken = {sound.gm_note for sound in load_sounds()} | set(range(UNKNOWN_FIRST_NOTE,
                                                                   UNKNOWN_FIRST_NOTE + UNKNOWN_LANE_COUNT))
    for family in families:
        if family.id not in lanes or not set(family.classes) <= classes or family.gm_note in taken:
            raise InstrumentDataError(f"{SOUNDS_FILE}: family {family.id!r} needs a lane, known classes and a free "
                                      "note")
    return families


def family_of(class_name: str) -> PercussionFamily | None:
    """The family a class belongs to, if any."""
    return next((family for family in load_families() if class_name in family.classes), None)


def family_of_note(note: int) -> PercussionFamily | None:
    return next((family for family in load_families() if family.gm_note == note), None)


def sound_classes() -> tuple[str, ...]:
    """The classes of the sound classifier, in table order and without repeats."""
    return tuple(dict.fromkeys(sound.class_name for sound in load_sounds()))


def drum_count(class_name: str) -> int:
    """How many drums of a class the table tells apart by pitch (1 if it has a single note)."""
    return max((sound.drum for sound in load_sounds() if sound.class_name == class_name), default=0) or 1


def sound_for(class_name: str, drum: int = 1) -> PercussionSound:
    """The sound of a class played on a drum (1 the highest); a drum the table lacks gives the nearest one."""
    candidates = [sound for sound in load_sounds() if sound.class_name == class_name]
    if not candidates:
        raise KeyError(f"unknown percussion class {class_name!r}")
    return min(candidates, key=lambda sound: abs(max(sound.drum, 1) - drum))


def unknown_lane(number: int) -> PercussionLane:
    """The lane of the `number`-th group of sounds no class names (1 is "Percussion 1")."""
    return PercussionLane(f"{UNKNOWN_LANE_PREFIX}{number}", f"Percussion {number}")


def unknown_lane_note(number: int) -> int:
    if not 1 <= number <= UNKNOWN_LANE_COUNT:
        raise ValueError(f"there are {UNKNOWN_LANE_COUNT} unnamed lanes, not {number}")
    return UNKNOWN_FIRST_NOTE + number - 1


def lane_notes(lane_id: str) -> tuple[int, ...]:
    """The notes the hits of a whole track of one lane are written with, the highest drum first: one per drum of the
    lane's sound with most drums (the open conga strokes, 2 drums), the family's note for the lane of a family and the
    numbered note of an unnamed lane. Raises KeyError for a lane the table does not know."""
    if lane_id.startswith(UNKNOWN_LANE_PREFIX):
        return (unknown_lane_note(int(lane_id.removeprefix(UNKNOWN_LANE_PREFIX))),)
    family = next((family for family in load_families() if family.id == lane_id), None)
    if family is not None:
        return (family.gm_note,)
    classes = list(dict.fromkeys(sound.class_name for sound in load_sounds() if sound.lane == lane_id))
    if not classes:
        raise KeyError(f"unknown percussion lane {lane_id!r}")
    widest = max(classes, key=drum_count)
    return tuple(sound_for(widest, drum).gm_note for drum in range(1, drum_count(widest) + 1))


def lane_classes(lane_id: str) -> tuple[str, ...]:
    """The classes of a lane's sounds, in the order of the table (the congas: muted and open); none for the lane of a
    family or an unnamed one."""
    return tuple(dict.fromkeys(sound.class_name for sound in load_sounds() if sound.lane == lane_id))


def sound_of_note(note: int) -> PercussionSound | None:
    """The sound of a note (the first of the table with that note); None for an unnamed lane or a foreign note."""
    return next((sound for sound in load_sounds() if sound.gm_note == note), None)


def lane_of_note(note: int) -> PercussionLane | None:
    """The lane a note belongs to: its sound's or an unnamed one; None if the note is no percussion of the table."""
    if UNKNOWN_FIRST_NOTE <= note < UNKNOWN_FIRST_NOTE + UNKNOWN_LANE_COUNT:
        return unknown_lane(note - UNKNOWN_FIRST_NOTE + 1)
    family = family_of_note(note)
    sound = sound_of_note(note)
    if family is None and sound is None:
        return None
    lane_id = family.id if family is not None else sound.lane
    return next(lane for lane in load_lanes() if lane.id == lane_id)


def stroke_of_note(note: int) -> PercussionStroke | None:
    """The stroke a note plays (its own row in instrument mode); None if the note is no percussion of the table."""
    lane = lane_of_note(note)
    if lane is None:
        return None
    sound = sound_of_note(note)
    if sound is None or lane.id != sound.lane:
        return PercussionStroke(lane.id, lane.name, lane.kit_lane, lane.id)
    return PercussionStroke(sound.class_name, lane.name, lane.kit_lane, lane.id, sound.articulation, sound.drum)


def playback_note(note: int) -> int:
    """The General MIDI note that plays a percussion note in the app: the note itself if it is General MIDI."""
    if UNKNOWN_FIRST_NOTE <= note < UNKNOWN_FIRST_NOTE + UNKNOWN_LANE_COUNT:
        return UNKNOWN_PLAYBACK_NOTES[note - UNKNOWN_FIRST_NOTE]
    family = family_of_note(note)
    if family is not None:
        return family.playback_note
    sound = sound_of_note(note)
    return sound.playback_note if sound is not None else note


def lane_order(lane: PercussionLane) -> int:
    """The position of a lane from top to bottom: the table order, and the unnamed ones after all of them."""
    lanes = [known.id for known in load_lanes()]
    return lanes.index(lane.id) if lane.id in lanes else len(lanes) + lane.number
