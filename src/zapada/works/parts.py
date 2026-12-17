"""Part menu, without interface: which parts a work has, with which instrument, whether they already have
notes and whether they can be transcribed.

The parts follow the work's track tree (zapada.audio.track_tree, the one model of every surface), in its order. Rules:

- Without separation, the work has a single part, `mix`, with the notes its file brought (a MIDI or a score) and no
  step of its own: a recording is transcribed from its separated tracks, so it waits for the separation.
- By default (`with_groups` False) the parts are the tree's transcription units: its leaves with a file of their own
  and the groups transcribed as a whole (the drums, a section split into lines). With `with_groups` the groups
  (Vocals, a family, a percussion set) and the leaves whose notes come from the drums (a drum piece, a percussion
  instrument) are parts too, never transcribed alone (`track-is-group`, `track-is-derived`): their notes are their
  leaves' (`track_tree.read_node_notes`).
- The separated piano uses its own stage (transcribe-piano-stem, source piano-stem).
- Solo instrument (`solo_part`): when, after the separation, a single part has real sound, the work is of that
  instrument alone and the part is transcribed from the original mix, not from its separated track (measured in
  docs/app.md, "Solo instrument": the mix gives the same notes or better). Every part keeps its track name, its stage
  and its notes source (the piano, `piano-stem`); its step reads `audio.wav` instead of the track (`Part.is_solo`).
  The drum kit alone keeps its 6 DrumSep pieces: its hits need them.
- The drum kit is transcribed as one part, `drums`, even when separated into 6 tracks: its hits come from all of them
  together, and without those tracks it cannot be transcribed (`drums-not-separated`).
- A SW track the curation sent to Discarded is not listed; a silent child track (stems.is_child_stem_audible) is
  listed but not transcribed (`track-silent`).
- Drums the curation took for percussion are transcribed whole, every sound in its own lane
  (zapada.transcription.percussion_hits), with `percussion` as suggested instrument.
- The instrument is the one the person chose (`instrument_choice` `user` in tracks.json); if it was the automatic
  suggestion (`suggested`), or the track was not transcribed, it is the current suggestion (by the track name or the
  curation). An unknown instrument is None (never a placeholder sheet): the `other` track with no units
  ("Unidentified instruments") and a unit whose head names no sheet are transcribed with no instrument.
- The units found in "other" (curation.json: a saxophone, an organ, a family such as Winds) are parts with their key
  as track ("other/saxophone"), their name and the instrument the curation suggested. They are transcribed from their
  file; if it is missing, `track-missing`. A family shown whole is one part; split, its instruments are.
- The lines of a section (Choir 1, Trumpet 2: zapada.transcription.section_split) go after their section, with their
  number and the section (and the section's curated unit, for its name), while the section shows as its lines. They
  are not transcribed alone (`track-is-line`): they come from transcribing the section.
- A track the person renamed to a catalog instrument (`track_names` of work.json) is that instrument: its sheet is the
  suggestion, so its viewer, its MIDI sound and its engine follow it (`with_chosen_instrument`). A single unpitched
  percussion instrument (congas, cajon) has no engine of its own: it is transcribed and read as percussion, every
  sound in its lane. A drum piece or a percussion track whose notes are the drums' keeps its sheet (its notes are
  hits), and so does a name of the person's own.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from zapada.audio.track_tree import (
    GroupKind,
    TrackNode,
    TreeRow,
    build_track_tree,
    drum_lanes,
    read_work_tracks,
    shown_lines,
    tree_rows,
    walk,
)
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.separation import stems
from zapada.separation.curated_tracks import CuratedUnit, instrument_for_name, read_current_curated_tracks
from zapada.separation.curation import TAXONOMY
from zapada.separation.grouping import GroupingSettings, read_grouping_settings
from zapada.separation.percussion_tracks import read_percussion_tracks_or_none
from zapada.separation.stem_curation import StemCuration, is_stem_kept, read_current_stem_curation
from zapada.separation.stem_naming import suggested_head
from zapada.transcription.track_notes import (
    CHOICE_SUGGESTED,
    CHOICE_USER,
    DRUM_TRACK,
    PIECE_LANES,
    UNIT_SEPARATOR,
    UNKNOWN_INSTRUMENT_PROFILE,
    is_derived_track,
    read_current_tracks_manifest,
    track_notes_file,
    track_source,
    transcription_mode,
)
from zapada.works.stages import PIANO_STEM_TRANSCRIPTION_STAGE, TRACK_TRANSCRIPTION_STAGE
from zapada.works.track_names import read_track_names
from zapada.works.work import NOTE_SOURCE_ORDER, PIANO_STEM_SOURCE, WorkPaths

MIX_PART = "mix"
PIANO_INSTRUMENT = "piano"
PERCUSSION_INSTRUMENT = "percussion"
DRUM_KIT_INSTRUMENT = "drum-kit"
SUGGESTED_INSTRUMENTS = {
    "vocals": "tenor",
    "lead_vocals": "tenor",
    "backing_vocals": "choir",
    "drums": DRUM_KIT_INSTRUMENT,
    "bass": "bass-4-string",
    "guitar": "guitar",
    "piano": PIANO_INSTRUMENT,
}
REASON_SILENT = "track-silent"
REASON_DRUMS_NOT_SEPARATED = "drums-not-separated"
REASON_TRACK_MISSING = "track-missing"
REASON_LINE = "track-is-line"
REASON_GROUP = "track-is-group"
REASON_DERIVED = "track-is-derived"
REASON_AUDIO_MISSING = "audio-missing"
REASON_NOT_SEPARATED = "work-not-separated"
GENERIC_FAMILY = "generic"
# Solo instrument (see the module): besides a single part with sound, a part counts as the only one when its
# separated track carries almost the whole mix (at least SOLO_DOMINANT_MIN_DB relative to it) and every other part
# sounds at least SOLO_LEAK_GAP_DB below. Measured on solo recordings (docs/app.md, "Solo instrument"): a solo guitar
# left a phantom bass at -16.8 dB from its low strings, with the guitar at -0.3 dB; in a band the loudest track is
# between -4 and -24 dB.
SOLO_DOMINANT_MIN_DB = -1.5
SOLO_LEAK_GAP_DB = 12.0


@dataclass(frozen=True, kw_only=True)
class Part:
    """A row of the Part menu. `reason` is the error code of why it cannot be transcribed (empty if it can); `stage` is
    the stage that transcribes it and `notes_source` the source of its notes (docs/formats.md; empty for a group or a
    derived leaf, whose notes come from `track_tree.read_node_notes`). `suggested_instrument` and `instrument` are
    None when the instrument is unknown. A curated unit carries its name (`name`), its catalog family (`family`) and
    the unit itself (`unit`); `node` is the part's node of the track tree (its name, kind and children)."""

    track: str
    suggested_instrument: str | None
    instrument: str | None
    notes_source: str
    has_notes: bool
    reason: str
    stage: str
    name: str = ""
    family: str = ""
    unit: CuratedUnit | None = None
    instrument_choice: str = CHOICE_SUGGESTED
    section: str = ""
    line: int = 0
    section_unit: CuratedUnit | None = None
    is_solo: bool = False
    node: TrackNode | None = field(default=None, compare=False)

    @property
    def can_transcribe(self) -> bool:
        return not self.reason

    @property
    def is_group(self) -> bool:
        return self.reason == REASON_GROUP


def mix_part(paths: WorkPaths) -> Part:
    """The only part of a work without separation: the notes its file brought (a MIDI or a score). No step transcribes
    it: a recording gets its notes once it is separated (`work-not-separated`)."""
    source = next((source for source in NOTE_SOURCE_ORDER if paths.notes_file(source).is_file()), NOTE_SOURCE_ORDER[0])
    return Part(track=MIX_PART, suggested_instrument=PIANO_INSTRUMENT, instrument=PIANO_INSTRUMENT, notes_source=source,
                has_notes=paths.notes_file(source).is_file(),
                reason=REASON_NOT_SEPARATED if paths.audio_file.is_file() else REASON_AUDIO_MISSING, stage="")


def is_percussion_track(curation: StemCuration | None, track: str) -> bool:
    """The drums track holds percussion that is not a drum kit: it is transcribed whole, every sound in its lane."""
    return track == DRUM_TRACK and curation is not None and curation.is_percussion


def transcribe_block_reason(manifest: stems.StemsManifest, track: str, curation: StemCuration | None = None) -> str:
    """Why a listed track cannot be transcribed (error code), or empty if it can: a silent child track, a SW track of
    a work not curated yet that is below the silence level, or a drum kit not split into its pieces (the SW
    tracks in Discarded are not listed)."""
    entry = manifest.entry(track)
    if track in stems.STEMS_FROM_MIX:
        if entry is not None and curation is None and not is_stem_kept(manifest, None, track):
            return REASON_SILENT
    elif entry is not None and not stems.is_child_stem_audible(manifest, track):
        return REASON_SILENT
    if (track == DRUM_TRACK and not is_percussion_track(curation, track)
            and any(manifest.entry(piece) is None for piece in stems.STEMS_FROM_DRUMS)):
        return REASON_DRUMS_NOT_SEPARATED
    return ""


def resolve_instrument(entry: dict, suggested: str | None) -> tuple[str | None, str]:
    """The instrument of a part and who chose it, from its tracks.json entry and the current suggestion: the one the
    person chose (`user`) stays; the automatic one (`suggested`) follows the current suggestion, and so does the generic
    sheet an older version recorded for an unknown instrument unless the person chose it."""
    recorded = str(entry.get("instrument") or "")
    choice = entry.get("instrument_choice")
    is_placeholder = recorded == UNKNOWN_INSTRUMENT_PROFILE and choice != CHOICE_USER
    if not recorded or choice == CHOICE_SUGGESTED or is_placeholder:
        return suggested, CHOICE_SUGGESTED
    return recorded, CHOICE_USER


def heard_instrument(curation: StemCuration | None, track: str) -> str | None:
    """The catalog instrument the classifier hears in the track when it refines what the track's name stands for (a
    double bass in the bass track), so its notes are transcribed with it; None when it hears nothing different. The
    person's own choice still wins (`resolve_instrument`); what they answered to "what is this track?" comes first."""
    answer = None if curation is None else curation.stem_answers.get(track)
    if answer is not None and answer.instrument is not None:
        return answer.instrument
    head = suggested_head(track, curation.naming if curation is not None else None)
    entry = TAXONOMY.get(head) if head else None
    return instrument_for_name(entry.catalog) if entry is not None and entry.catalog else None


def is_piano_stem(track: str, suggested_instrument: str | None) -> bool:
    """The piano track heard as a piano: transcribed by its own stage (transcribe-piano-stem, Transkun) into the work's
    piano notes. Heard or answered as another instrument (a bandoneon, `heard_instrument`), it is a track like any
    other, transcribed with that instrument's engines into its own notes."""
    return track == stems.PIANO_STEM and suggested_instrument == PIANO_INSTRUMENT


def track_part(paths: WorkPaths, manifest: stems.StemsManifest, transcribed: dict, track: str,
               curation: StemCuration | None = None) -> Part:
    suggested = (PERCUSSION_INSTRUMENT if is_percussion_track(curation, track)
                 else heard_instrument(curation, track) or SUGGESTED_INSTRUMENTS.get(track))
    reason = transcribe_block_reason(manifest, track, curation)
    if is_piano_stem(track, suggested):
        has_notes = paths.notes_file(PIANO_STEM_SOURCE).is_file()
        return Part(track=track, suggested_instrument=suggested, instrument=suggested, notes_source=PIANO_STEM_SOURCE,
                    has_notes=has_notes, reason=reason,
                    stage=PIANO_STEM_TRANSCRIPTION_STAGE)
    instrument, choice = resolve_instrument(transcribed.get(track, {}), suggested)
    return Part(track=track, suggested_instrument=suggested, instrument=instrument, notes_source=track_source(track),
                has_notes=track_notes_file(paths, track).is_file(), reason=reason,
                stage=TRACK_TRANSCRIPTION_STAGE, instrument_choice=choice)


def unit_part(paths: WorkPaths, transcribed: dict, unit: CuratedUnit) -> Part:
    instrument, choice = resolve_instrument(transcribed.get(unit.key, {}), unit.instrument)
    reason = "" if (paths.stems_dir / unit.file).is_file() else REASON_TRACK_MISSING
    return Part(track=unit.key, suggested_instrument=unit.instrument, instrument=instrument,
                notes_source=track_source(unit.key), has_notes=track_notes_file(paths, unit.key).is_file(),
                reason=reason, stage=TRACK_TRANSCRIPTION_STAGE, name=unit.name, family=unit.family,
                unit=unit, instrument_choice=choice)


def line_part(paths: WorkPaths, node: TrackNode, section: Part) -> Part:
    """A line of a section: the section's instrument, not transcribed alone."""
    return Part(track=node.id, suggested_instrument=section.instrument, instrument=section.instrument,
                notes_source=track_source(node.id), has_notes=track_notes_file(paths, node.id).is_file(),
                reason=REASON_LINE, stage=TRACK_TRANSCRIPTION_STAGE, family=section.family,
                instrument_choice=section.instrument_choice, section=section.track, line=node.line,
                section_unit=section.unit)


def group_part(node: TrackNode) -> Part:
    """A group of the tree as a part: never transcribed, its notes are its leaves'."""
    unit = node.unit
    return Part(track=node.id, suggested_instrument=None, instrument=None, notes_source="",
                has_notes=any(leaf.has_notes for leaf in node.leaves()), reason=REASON_GROUP, stage="",
                name=unit.name if unit is not None else "", family=unit.family if unit is not None else "", unit=unit)


def derived_part(node: TrackNode) -> Part:
    """A drum piece or a percussion instrument (a DrumSep track of percussion drums too): its notes are the drums' of
    its lane."""
    instrument = DRUM_KIT_INSTRUMENT if node.id in PIECE_LANES and not node.lanes else PERCUSSION_INSTRUMENT
    return Part(track=node.id, suggested_instrument=instrument, instrument=instrument, notes_source="",
                has_notes=node.has_notes, reason=REASON_DERIVED, stage="")


def chosen_sheet(instrument_id: str) -> str:
    """The sheet a track renamed to a catalog instrument is transcribed and read with: the instrument's own, or the
    percussion sheet for a single unpitched percussion instrument, which no engine transcribes alone."""
    try:
        instrument = load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return instrument_id
    return instrument_id if transcription_mode(instrument) is not None else PERCUSSION_INSTRUMENT


def with_chosen_instrument(part: Part, node: TrackNode) -> Part:
    """The part of a track the person renamed to a catalog instrument, with that instrument as its sheet (see the
    module). The choice is recorded as the suggestion of the moment, so giving the track back its own name gives it
    back its own sheet as well."""
    chosen = node.chosen_instrument
    if chosen is None or part.reason == REASON_DERIVED:
        return part
    sheet = chosen_sheet(chosen)
    return replace(part, suggested_instrument=sheet, instrument=sheet, instrument_choice=CHOICE_SUGGESTED)


def is_transcription_unit(node: TrackNode) -> bool:
    """A node transcribed on its own: a leaf with a file, the drums (its pieces and percussion come from its notes)
    or a section (its lines come from its notes)."""
    if is_derived_track(node.id):
        return False
    return not node.children or node.id == DRUM_TRACK or node.group_kind == GroupKind.SECTION


def available_parts(work_root: Path, grouping: GroupingSettings | None = None,
                    with_groups: bool = False) -> list[Part]:
    """The parts of the work for the Part menu, in the tree's order, with the solo one marked (`solo_part`).
    `grouping` are the person's grouping settings (by default, those of the environment the app gives its steps);
    `with_groups` adds the groups and the derived leaves. Raises CodedError if tracks.json or curation.json are broken;
    a curation.json of an older format counts as none, so the separated tracks still show until Reprocess writes it
    again."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return [mix_part(paths)]
    grouping = grouping or read_grouping_settings()
    tracks_manifest = read_current_tracks_manifest(paths)
    transcribed = tracks_manifest["tracks"]
    curation = read_current_stem_curation(paths.curation_file)
    curated = read_current_curated_tracks(paths.curation_file, grouping)
    lines, _ = shown_lines(curated, tracks_manifest, grouping)
    with_notes = frozenset(track for track in transcribed if track_notes_file(paths, track).is_file())
    tree = build_track_tree(manifest, with_notes, curated, lines, drum_lanes(tracks_manifest),
                            read_percussion_tracks_or_none(paths.percussion_tracks_file), read_track_names(paths))
    parts: list[Part] = []
    sections: dict[str, Part] = {}
    for node in walk(tree):
        if node.line:
            part = line_part(paths, node, sections[node.parent])
        elif is_derived_track(node.id):
            part = derived_part(node)
        elif not is_transcription_unit(node):
            part = group_part(node)
        elif node.unit is not None:
            part = unit_part(paths, transcribed, node.unit)
        else:
            part = track_part(paths, manifest, transcribed, node.id, curation)
        part = replace(with_chosen_instrument(part, node), node=node)
        if node.group_kind == GroupKind.SECTION:
            sections[node.id] = part
        if with_groups or part.reason not in (REASON_GROUP, REASON_DERIVED):
            parts.append(part)
    listed = {node.id for node in walk(tree)}
    parts += [track_part(paths, manifest, transcribed, stem.name, curation) for stem in manifest.stems
              if stem.name not in listed and stem.name not in stems.ALL_STEMS]
    solo = solo_part(parts, curation)
    return [as_solo(part) if part is solo else part for part in parts]


def leaves_to_transcribe(work_root: Path, grouping: GroupingSettings | None = None) -> tuple[str, ...]:
    """The units of "other" that are leaves now and have no notes yet: what to queue (CPU) after a change of the
    grouping settings re-derives the tree, the same way a manual Split does. The tree is derived on read, so nothing
    is separated again."""
    return tuple(part.track for part in sounding_parts(available_parts(work_root, grouping))
                 if part.unit is not None and not part.has_notes)


def mix_stem_of(track: str) -> str:
    """The SW track a part comes from: the parent of a child track (lead vocals, a drum piece) or of a curated unit of
    Other, otherwise the track itself."""
    if UNIT_SEPARATOR in track:
        return track.split(UNIT_SEPARATOR, 1)[0]
    return next((parent for parent, children in stems.STEM_CHILDREN.items() if track in children), track)


def sounding_parts(parts: list[Part]) -> list[Part]:
    """The parts with something to transcribe, as transcribe-tracks reads them: the transcription units that can be
    transcribed, without the lines of a section (they come from it), the groups and the derived leaves."""
    return [part for part in parts if part.can_transcribe and not part.line]


def solo_part(parts: list[Part], curation: StemCuration | None) -> Part | None:
    """The part of a solo instrument, or None if the work has several (see the module and SOLO_DOMINANT_MIN_DB). The
    levels are those the curation measured for each SW track against the mix."""
    sounding = sounding_parts(parts)
    if len(sounding) == 1:
        return sounding[0]
    if len(sounding) < 2 or curation is None:
        return None
    levels = {part.track: curation.levels.get(mix_stem_of(part.track)) for part in sounding}
    if any(level is None for level in levels.values()):
        return None
    dominant_level = max(levels.values())
    dominant = [part for part in sounding if levels[part.track] == dominant_level]
    others = [part for part in sounding if mix_stem_of(part.track) != mix_stem_of(dominant[0].track)]
    if (len(dominant) != 1 or dominant_level < SOLO_DOMINANT_MIN_DB
            or any(levels[part.track] > dominant_level - SOLO_LEAK_GAP_DB for part in others)):
        return None
    return dominant[0]


def as_solo(part: Part) -> Part:
    """The solo part: it keeps its track, stage and notes source, and its step reads audio.wav because of
    `is_solo`."""
    return replace(part, is_solo=True)


def find_solo_part(work_root: Path) -> Part | None:
    """The solo part of a work, or None if it has several or is not separated."""
    return next((part for part in available_parts(work_root) if part.is_solo), None)


def instrument_family(instrument_id: str | None) -> str:
    """The catalog family of an instrument (its color in the lanes), or the generic one if it is unknown or the catalog
    lacks it."""
    if instrument_id is None:
        return GENERIC_FAMILY
    try:
        return load_catalog().get(instrument_id).family
    except InstrumentNotFoundError:
        return GENERIC_FAMILY


def section_line_parts(parts: list[Part], section: Part | None) -> list[Part]:
    """The lines with notes of the part if it is a section shown as its lines (highest first); otherwise none."""
    if section is None or section.line:
        return []
    return [part for part in parts if part.section == section.track and part.has_notes]


def part_tree_rows(work_root: Path, parts: list[Part], grouping: GroupingSettings | None = None) -> tuple[TreeRow, ...]:
    """The parts as the rows of a selector, in the order and with the nesting of the track tree (see
    `track_tree.tree_rows`): Vocals as the title of its lead and backing, a family over its instruments, the lines
    under their section. Raises CodedError if curation.json is broken."""
    tree = read_work_tracks(work_root, grouping or read_grouping_settings()).tree
    return tree_rows(tree, [part.track for part in parts])
