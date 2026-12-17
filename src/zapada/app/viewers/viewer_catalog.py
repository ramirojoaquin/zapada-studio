"""Which viewer shows each part, without interface: the native one of its instrument first and then the others
to "read in another instrument", with the reason of those that do not fit that part.

The viewers are those of the stage (`view_state.VIEWERS`): piano, staff, roll, tablature, the string viewers
(guitar, bass, ukulele and bowed, `string_viewer`), the fingering viewers (keys, valves, slide, harmonica, bandoneon,
button accordion and piano accordion, `fingering_lines`) and the song viewers: drums, voice and karaoke. The karaoke
shows the lyrics of the work and fits any part; the drums only fit unpitched parts (their hits), and the others only
pitched parts. The native one comes from the family of the instrument of the part (`NATIVE_VIEWER_BY_FAMILY`), except
the string and fingering ones, which come from the instrument (`string_viewer_of` and `fingering_viewer_for`), and
those set per instrument (`NATIVE_VIEWER_BY_INSTRUMENT`: the generic ones, the drums and the Stradella bass). A native
viewer that does not fit the part (unpitched percussion on the piano) falls back to the roll. Extension point: each
new family viewer adds its id to `view_state.VIEWERS`, its entry here in `NATIVE_VIEWER_BY_FAMILY` (or per instrument
in `family_viewer_of`), its rule in `viewer_block_reason` and its panel in `stage.Stage`; the menu, the per work saving
and the export take it from here.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from zapada.app.viewers.winds.fingering_lines import (
    FINGERING_VIEWERS,
    HARMONICA_VIEWER,
    PIANO_ACCORDION_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    fingering_viewer_for,
)
from zapada.audio.track_tree import GroupKind
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.separation.stems import PIANO_STEM
from zapada.works.parts import MIX_PART, REASON_DERIVED, REASON_GROUP, Part, is_piano_stem
from zapada.works.view_state import DEFAULT_STAGE_SLOTS, STRING_VIEWERS, VIEWERS, StageSlot

PIANO_VIEWER, STAFF_VIEWER, ROLL_VIEWER, TABLATURE_VIEWER = VIEWERS[:4]
GUITAR_VIEWER, BASS_VIEWER, UKULELE_VIEWER, BOWED_VIEWER = STRING_VIEWERS
DRUM_VIEWER, PERCUSSION_VIEWER, VOICE_VIEWER, KARAOKE_VIEWER = VIEWERS[-4:]
# Groups of the string viewers, by instrument (adding an instrument is adding a sheet): fretted, it is a bass if
# its lowest string is at E1 or lower, a guitar if it has 6 strings or more and otherwise a ukulele (the viewer of the
# small plucked strings: mandolin, charango, cuatro, banjo, cavaquinho, bouzouki); bowed, the violin.
BASS_LOWEST_STRING = 28
GUITAR_MIN_STRINGS = 6
NATIVE_VIEWER_BY_FAMILY = {
    "keyboard": PIANO_VIEWER,
    "fretted": TABLATURE_VIEWER,
    # The mallets (marimba, xylophone, vibraphone, glockenspiel) and the symphonic timpani on the keyboard;
    # unpitched percussion does not fit the piano and falls back to the roll, except the drum kit, which has its viewer
    # per instrument.
    "percussion": PIANO_VIEWER,
    "generic": ROLL_VIEWER,
    "voice": VOICE_VIEWER,
    "woodwind": WOODWIND_VIEWER,
    "brass": VALVES_VIEWER,
    "bowed": STAFF_VIEWER,
    "harmonica": HARMONICA_VIEWER,
}
# The Stradella bass is the left hand of the piano accordion: its viewer draws both hands.
NATIVE_VIEWER_BY_INSTRUMENT = {"staff": STAFF_VIEWER, "tablature": TABLATURE_VIEWER, "roll": ROLL_VIEWER,
                               "drum-kit": DRUM_VIEWER, "percussion": PERCUSSION_VIEWER,
                               "stradella-accordion": PIANO_ACCORDION_VIEWER}
# Instrument the tablature reads a part with when it is not a fretted string one.
DEFAULT_TABLATURE_INSTRUMENT = "guitar"
# Viewers that need pitches: an unpitched part (drums, percussion) shows in the roll, which shows it per piece, and in
# the drums and percussion viewers, which only fit those parts.
PITCHED_VIEWERS = (PIANO_VIEWER, STAFF_VIEWER, TABLATURE_VIEWER, *STRING_VIEWERS, *FINGERING_VIEWERS, VOICE_VIEWER)
UNPITCHED_VIEWERS = (DRUM_VIEWER, PERCUSSION_VIEWER)
REASON_NEEDS_PITCHES = "viewer-needs-pitches"
REASON_NEEDS_HITS = "viewer-needs-hits"
REASON_ALREADY_SHOWN = "viewer-already-shown"
GENERIC_FAMILY = "generic"
PERCUSSION_FAMILY = "percussion"


@dataclass(frozen=True)
class ViewerChoice:
    """An option of the Viewer menu: `reason` is why it cannot be chosen (empty if it can)."""

    viewer: str
    is_native: bool
    reason: str = ""

    @property
    def is_available(self) -> bool:
        return not self.reason


@cache
def find_instrument(instrument_id: str) -> Instrument | None:
    try:
        return load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return None


def instrument_family(instrument_id: str) -> str:
    instrument = find_instrument(instrument_id)
    return instrument.family if instrument is not None else GENERIC_FAMILY


def is_pitched_instrument(instrument_id: str) -> bool:
    """The drums and the unpitched percussion have no notes to read on a keyboard or a staff. An instrument of
    another family without a fixed range (the synthesizer, the button accordion) does have pitches."""
    instrument = find_instrument(instrument_id)
    return instrument is None or instrument.family != PERCUSSION_FAMILY or instrument.is_pitched


def string_viewer_of(instrument: Instrument | None) -> str:
    """The string viewer of an instrument (empty if it is not a string one)."""
    if instrument is None or not instrument.strings:
        return ""
    if instrument.family == "bowed":
        return BOWED_VIEWER
    if instrument.family != "fretted":
        return ""
    if min(instrument.strings) <= BASS_LOWEST_STRING:
        return BASS_VIEWER
    return GUITAR_VIEWER if len(instrument.strings) >= GUITAR_MIN_STRINGS else UKULELE_VIEWER


def string_viewer_instruments(viewer: str) -> list[Instrument]:
    """The instruments a string viewer reads, in catalog order."""
    return [instrument for instrument in load_catalog().instruments if string_viewer_of(instrument) == viewer]


def string_viewer_instrument(viewer: str, part_instrument_id: str, chosen_id: str = "") -> Instrument:
    """The instrument a string viewer reads the part with: the chosen one if it is in its group, otherwise the one of
    the part if it is in its group and, otherwise, the one of the viewer id (guitar, 4 string bass, ukulele or
    violin)."""
    for instrument_id in (chosen_id, part_instrument_id):
        instrument = find_instrument(instrument_id) if instrument_id else None
        if string_viewer_of(instrument) == viewer:
            return instrument
    return find_instrument(viewer)


def family_viewer_of(instrument: Instrument) -> str:
    """The own viewer of an instrument: the string or the fingering one (the slide brass and the bandoneon have their
    own even if their family has another); empty if it has none."""
    return string_viewer_of(instrument) or fingering_viewer_for(instrument) or ""


# The instrument a viewer decision is taken with for a part: the group kinds with their own viewer stand for it (the
# voices open the voice viewer, a drum kit the drums, a percussion set the percussion); a piece of the kit or an
# instrument of the percussion is read by the percussion viewer, in instrument mode; and a part without an instrument
# (a family, a leaf of unknown instrument) reads in the roll, which names it "Notes".
VIEWER_INSTRUMENT_BY_GROUP_KIND = {GroupKind.VOICES: "choir", GroupKind.DRUM_KIT: "drum-kit",
                                   GroupKind.PERCUSSION_SET: "percussion"}
NOTES_INSTRUMENT = "roll"


def viewer_instrument(part: Part | None) -> str:
    """The instrument the viewers decide with for a part: the one its group kind stands for (unless the person renamed
    the group to an instrument), a derived leaf's percussion, its own or the generic one that reads in the roll
    (`NOTES_INSTRUMENT`)."""
    if part is None:
        return NOTES_INSTRUMENT
    kind = part.node.group_kind if part.node is not None else None
    # A drums track that is itself transcribed keeps the instrument the work chose for it (a drum kit or percussion),
    # and a group the person renamed to a catalog instrument is read as that instrument.
    is_chosen_track = ((kind == GroupKind.DRUM_KIT and bool(part.notes_source) and bool(part.instrument))
                       or (part.node is not None and part.node.chosen_instrument is not None
                           and bool(part.instrument)))
    if kind in VIEWER_INSTRUMENT_BY_GROUP_KIND and not is_chosen_track:
        return VIEWER_INSTRUMENT_BY_GROUP_KIND[kind]
    if part.reason == REASON_DERIVED:
        return "percussion"
    return part.instrument or NOTES_INSTRUMENT


def opens_in_own_viewer(part: Part) -> bool:
    """Whether choosing the part moves the stage slot to the viewer made for it, even when the viewer it is in could
    read it: a group (voices, kit, set, family), a leaf derived from a drums track and a track of no known
    instrument."""
    node = part.node
    is_in_tree = node is not None and (node.group_kind is not None or bool(node.ancestors))
    return is_in_tree or part.reason in (REASON_GROUP, REASON_DERIVED) or part.instrument is None


def native_viewer(instrument_id: str) -> str:
    if instrument_id in NATIVE_VIEWER_BY_INSTRUMENT:
        return NATIVE_VIEWER_BY_INSTRUMENT[instrument_id]
    instrument = find_instrument(instrument_id)
    viewer = family_viewer_of(instrument) if instrument is not None else ""
    if viewer:
        return viewer
    viewer = NATIVE_VIEWER_BY_FAMILY.get(instrument_family(instrument_id), ROLL_VIEWER)
    return viewer if not viewer_block_reason(viewer, instrument_id) else ROLL_VIEWER


# Groups of the "View as" picker: id and the families of the catalog each one gathers, in menu order. The pitched
# percussion (marimba, vibraphone, timpani) reads on a keyboard, so it goes with the keyboards.
READ_AS_GROUPS = (("keyboards", ("keyboard", "percussion")), ("strings", ("fretted", "bowed")),
                  ("winds", ("woodwind", "harmonica")), ("brass", ("brass",)), ("voice", ("voice",)))


@dataclass(frozen=True)
class ReadAsGroup:
    """A group of the "View as" picker: `group` is its id (`READ_AS_GROUPS`) and `instruments` the sheets, in catalog
    order."""

    group: str
    instruments: tuple[Instrument, ...]


def read_as_groups() -> tuple[ReadAsGroup, ...]:
    """Every pitched instrument of the catalog by family group: any melodic track can be read as any of them."""
    groups = []
    for group, families in READ_AS_GROUPS:
        instruments = tuple(instrument for family in families for instrument in load_catalog().instruments
                            if instrument.family == family and instrument.is_pitched)
        if instruments:
            groups.append(ReadAsGroup(group, instruments))
    return tuple(groups)


def read_as_viewer(instrument_id: str) -> str:
    """The viewer that shows a track read as that instrument: the own viewer of the instrument."""
    return native_viewer(instrument_id)


def is_read_as_instrument(instrument_id: str) -> bool:
    """Whether the id is an instrument of the picker (a pitched one of the catalog's families)."""
    return any(instrument.id == instrument_id for group in read_as_groups() for instrument in group.instruments)


def viewer_block_reason(viewer: str, instrument_id: str) -> str:
    """Why a viewer does not fit a part with that instrument (empty if it fits)."""
    is_pitched = is_pitched_instrument(instrument_id)
    if viewer in PITCHED_VIEWERS and not is_pitched:
        return REASON_NEEDS_PITCHES
    if viewer in UNPITCHED_VIEWERS and is_pitched:
        return REASON_NEEDS_HITS
    return ""


def viewer_choices(instrument_id: str, shown_elsewhere: tuple[str, ...] = ()) -> list[ViewerChoice]:
    """The options of the Viewer menu for a part: the native one first and the others in VIEWERS order. A viewer
    already in the other stage slot is not repeated."""
    native = native_viewer(instrument_id)
    ordered = [native] + [viewer for viewer in VIEWERS if viewer != native]
    choices = []
    for viewer in ordered:
        reason = viewer_block_reason(viewer, instrument_id)
        if not reason and viewer in shown_elsewhere:
            reason = REASON_ALREADY_SHOWN
        choices.append(ViewerChoice(viewer, viewer == native, reason))
    return choices


def tablature_instrument(instrument_id: str) -> Instrument:
    """The instrument the tablature reads the part with: its own if it is a fretted string one, otherwise the guitar."""
    instrument = find_instrument(instrument_id)
    if instrument is not None and instrument.family == "fretted" and instrument.strings:
        return instrument
    return load_catalog().get(DEFAULT_TABLATURE_INSTRUMENT)


def user_track(parts: list[Part], play_along_track: str | None) -> str:
    """The user's part: the I play one if the work has it; otherwise the solo instrument's (parts.solo_part), the piano
    one or the first."""
    tracks = [part.track for part in parts]
    if play_along_track in tracks:
        return play_along_track
    solo = next((part.track for part in parts if part.is_solo), None)
    if solo is not None:
        return solo
    for track in (PIANO_STEM, MIX_PART):
        if track in tracks:
            return track
    return tracks[0] if tracks else MIX_PART


def resolve_part(parts: list[Part], slot: StageSlot, play_along_track: str | None) -> Part | None:
    """The part a stage slot shows (empty is the user's); None if the work no longer has it."""
    track = slot.part or user_track(parts, play_along_track)
    return next((part for part in parts if part.track == track), None)


def default_slots(parts: list[Part]) -> tuple[StageSlot, ...]:
    """The stage of a work without a saved view: the piano, or the own viewer of a solo instrument with its part
    (zapada.works.parts.solo_part: a violin opens on the violin, a voice on the voice viewer)."""
    solo = next((part for part in parts if part.is_solo), None)
    if solo is None or solo.track == PIANO_STEM:
        return DEFAULT_STAGE_SLOTS
    return (StageSlot(native_viewer(viewer_instrument(solo)), solo.track),)


def is_main_part(part: Part | None) -> bool:
    """The piano or mix part is read from the note sources of the work (piano Source and Compare); the others, a piano
    track heard as another instrument among them (parts.is_piano_stem), from their per track transcription."""
    return part is None or part.track == MIX_PART or is_piano_stem(part.track, part.suggested_instrument)


def split_viewer(slots: tuple[StageSlot, ...], instrument_id: str = "piano") -> str:
    """The viewer added on splitting: the staff beside the piano, otherwise the first free one that fits the part
    (the drums add the roll)."""
    used = {slot.viewer for slot in slots}
    preferred = (STAFF_VIEWER,) if PIANO_VIEWER in used else (PIANO_VIEWER, STAFF_VIEWER)
    candidates = [viewer for viewer in (*preferred, *VIEWERS) if viewer not in used]
    return next((viewer for viewer in candidates if not viewer_block_reason(viewer, instrument_id)), candidates[0])
