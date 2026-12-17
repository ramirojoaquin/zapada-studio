"""The work's track tree and the rules of Play along, without Qt: the one model every surface reads (Tracks panel,
docked mixer, multitrack, Part menu, viewers, Play along, import dialog, exports, command palette, spectrogram
selector). Contract in docs/formats.md ("Track tree").

`build_track_tree` is the only place that builds a work's tracks, from `stems.json`, `curation.json` and
`midi/tracks.json`; `read_work_tracks` reads those files and builds it. Each node is a leaf (one instrument, one drum
piece, one percussion instrument, one line of a section) or a group of 2 or more children (`GroupKind`: voices, drum
kit, percussion set, family, section) with its own controls and the union of its leaves' notes. Rules:

- R1. Every detected track is a node; the `other` stem is never a group nor a name: its units are top-level nodes and
  its remainder is the hidden residue of the mixer.
- R2. A group has 2 or more children; one left with a single child is replaced by it.
- R3. Children are disjoint by taxonomy (the curation nests them: Strings > Bowed strings > Violin). Brass and
  Woodwinds are never one group: told apart clearly they are 2 top-level families, otherwise one Winds leaf
  (`curated_tracks`).
- R4. A family shows as its instruments by the grouping settings (`zapada.separation.grouping`).
- R5. A section shows as its lines when they are all clean (or the person split it).
- R6. Drums: a drum kit groups its DrumSep pieces (and the percussion beside it); percussion split by DrumSep groups
  its kept tracks (percussion.json), each with its own audio and named by the 1 or 2 lanes it holds, or
  "Unidentified percussion" when it holds no clear one. Percussion not
  split (before separate-drums, or when every track was near empty) groups the instruments its transcription found
  (`lanes` of tracks.json with at least MIN_PERCUSSION_CHILD_HITS hits), whose sound is inside the drums file
  (`AudioKind.SHARED`). Before the transcription the drums are one leaf named by the verdict.
- R7. Top-level order: vocals, drums, bass, guitar, piano, then the units of "other" in curation order.
- R8. `other` with no units is one leaf, "Unidentified instruments".

Each node is named once, by `name_of` (a `NodeName`: its kind, the English text and the id it is translated from);
the app translates that and nothing else. A name the person gave a track (`track_names` of work.json,
`zapada.works.track_names`) replaces the one the tree would give it: a catalog instrument as a `catalog` name, a text of
their own as a `typed` one, and the node carries the choice in `renamed`. The rest are pure rules that the Tracks panel
and Play along use.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Container, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

from zapada.audio.mix_state import CuratedMix, MixPreset, MixState, TrackSettings, TrackSource
from zapada.instruments.percussion_sounds import PercussionLane, lane_order, load_lanes, unknown_lane
from zapada.separation.curated_tracks import CuratedTracks, CuratedUnit, DiscardedHead, read_current_curated_tracks
from zapada.separation.grouping import (
    DEFAULT_GROUPING,
    GroupingSettings,
    are_lines_split,
    is_family_split,
    read_grouping_settings,
)
from zapada.separation.percussion_tracks import (
    PercussionTracks,
    held_lanes,
    read_percussion_tracks_or_none,
    unidentified_count,
)
from zapada.separation.stem_curation import DRUMS_DOUBT_NAME
from zapada.separation.stems import (
    OTHERS_STEM,
    STEM_CHILDREN,
    STEMS_FROM_DRUMS,
    STEMS_FROM_MIX,
    StemsManifest,
    read_manifest_or_none,
)
from zapada.transcription.notes_io import read_notes_file
from zapada.transcription.section_split import LINE_SEPARATOR, ORIGIN_SECTION_LINE
from zapada.transcription.track_notes import (
    DRUM_TRACK,
    PERCUSSION_SET_TRACK,
    derived_notes,
    is_derived_track,
    percussion_child,
    read_current_tracks_manifest,
    track_notes_file,
)
from zapada.works.track_names import TrackName, read_track_names
from zapada.works.work import WorkPaths

VOCALS = "vocals"
OTHER = OTHERS_STEM
# Order of the top-level tracks (R7): vocals and drums first, then the rest of the stems of the mix; the units of
# "other" take its place.
TOP_LEVEL_ORDER = (VOCALS, "drums", *(stem for stem in STEMS_FROM_MIX if stem not in (VOCALS, "drums")))
CHILDREN_OF = STEM_CHILDREN
# Instrument catalog sheet that draws each track's icon, with its family.
TRACK_INSTRUMENTS = {
    "vocals": ("soprano", "voice"), "lead_vocals": ("soprano", "voice"), "backing_vocals": ("choir", "voice"),
    "drums": ("drum-kit", "percussion"), "bass": ("bass-4-string", "fretted"), "guitar": ("guitar", "fretted"),
    "piano": ("piano", "keyboard"), "other": ("staff", "generic"), "percussion": ("timpani", "percussion"),
}
# The drums track when the curation took it for orchestral percussion: same id in the mixer, other name and icon.
PERCUSSION = "percussion"
# Catalog instruments that are "the track itself": choosing them does not warn that they sound inside another.
NATIVE_INSTRUMENTS = {
    "guitar": frozenset({"guitar", "guitar-7-string", "guitar-12-string"}),
    "bass": frozenset({"bass-4-string", "bass-5-string", "bass-6-string", "fretless-bass", "double-bass"}),
    "piano": frozenset({"piano"}),
    "drums": frozenset({"drum-kit"}),
    "backing_vocals": frozenset({"choir"}),
}
# Families whose voice sounds in the voices track (lead if it is separated).
VOICE_FAMILY = "voice"
# Number of tracks that keys 1 to 6 choose in the Play along panel.
NUMBERED_PART_KEYS = 6
# R6: a percussion instrument is a node once its transcription found at least this many hits of it (fewer are strays
# that stay inside the drums' notes).
MIN_PERCUSSION_CHILD_HITS = 8
# English names of the stems and the drum pieces: the one source of these names, written as they are by the exports
# and translated by the app (`data_names.track_name`).
STEM_NAMES = {"vocals": "Vocals", "lead_vocals": "Lead vocals", "backing_vocals": "Backing vocals", "drums": "Drums",
              "bass": "Bass", "guitar": "Guitar", "piano": "Piano"}
DRUM_PIECE_NAMES = {"kick": "Kick", "snare": "Snare", "toms": "Toms", "hi_hat": "Hi-hat", "ride": "Ride cymbal",
                    "crash": "Crash cymbal"}
# The id each drums verdict names its node with, and its English name.
DRUM_KIT_NAME_KEY = "drum-kit"
PERCUSSION_NAME_KEY = "percussion"
DRUMS_DOUBTFUL_NAME_KEY = "drums-doubtful"
GROUP_KIND_NAMES = {DRUM_KIT_NAME_KEY: "Drum kit", PERCUSSION_NAME_KEY: "Percussion",
                    DRUMS_DOUBTFUL_NAME_KEY: DRUMS_DOUBT_NAME}
UNIDENTIFIED_NAME = "Unidentified instruments"
# A DrumSep track of percussion drums that no lane names (R6), and its numbered form when there are several.
UNIDENTIFIED_PERCUSSION_KEY = "unidentified-percussion"
UNIDENTIFIED_PERCUSSION_NAME = "Unidentified percussion"
# A DrumSep track of percussion drums named after 2 lanes: the English pattern of `NameKind.PERCUSSION_PAIR`.
PERCUSSION_PAIR_PATTERN = "{first} and {second}"


class NodeKind(StrEnum):
    LEAF = "leaf"
    GROUP = "group"


class GroupKind(StrEnum):
    VOICES = "voices"
    DRUM_KIT = "drum-kit"
    PERCUSSION_SET = "percussion-set"
    FAMILY = "family"
    SECTION = "section"


class AudioKind(StrEnum):
    """`own`: the node has a file (a SW stem, a DrumSep track, a Mega head, a line mask). `shared`: its sound is inside
    its parent's file and cannot be isolated (each percussion instrument the transcription of percussion that was not
    split found, the percussion beside a drum kit)."""

    OWN = "own"
    SHARED = "shared"


class NameKind(StrEnum):
    """Where a node's name comes from: a SW stem (`stem`), a Mega head of the taxonomy or a stored doubt name
    (`head`), a catalog sheet the person chose (`catalog`) or an answer with no sheet (`answer`), a line of a section
    (`line`), a percussion instrument (`percussion-lane`), a DrumSep track of percussion holding 2 of them
    (`percussion-pair`, whose `parts` are their names) or none clearly (`unidentified-percussion`), a DrumSep piece
    (`drum-piece`), the drums verdict (`group-kind`: drum kit, percussion or doubtful), the `other` stem with no
    units (`unidentified`) or a name the person typed for the track, shown as typed (`typed`)."""

    STEM = "stem"
    HEAD = "head"
    CATALOG = "catalog"
    ANSWER = "answer"
    LINE = "line"
    PERCUSSION_LANE = "percussion-lane"
    PERCUSSION_PAIR = "percussion-pair"
    UNIDENTIFIED_PERCUSSION = "unidentified-percussion"
    DRUM_PIECE = "drum-piece"
    GROUP_KIND = "group-kind"
    UNIDENTIFIED = "unidentified"
    TYPED = "typed"


@dataclass(frozen=True)
class NodeName:
    """A node's name as data: `kind`, the id the app translates it from (`key`: the stem, head, catalog sheet, lane,
    piece or verdict id), its English text (`text`, as stored or as the English table gives it) and, for a line, an
    unnamed percussion instrument or one of several unidentified percussion tracks, its number. A line also carries
    its section's name, a pair of percussion instruments their 2 names (`parts`). The English label is
    `english`; the app's `track_visuals.track_label` gives it in the person's language."""

    kind: NameKind
    key: str
    text: str
    number: int = 0
    section: NodeName | None = None
    parts: tuple[NodeName, ...] = ()

    @property
    def english(self) -> str:
        if self.kind == NameKind.LINE and self.section is not None:
            return f"{self.section.english} {self.number}"
        if self.kind == NameKind.PERCUSSION_PAIR:
            first, second = self.parts
            return PERCUSSION_PAIR_PATTERN.format(first=first.english, second=second.english)
        if self.kind == NameKind.UNIDENTIFIED_PERCUSSION and self.number:
            return f"{self.text} {self.number}"
        return self.text


@dataclass(frozen=True)
class TrackNode:
    """A node of the tree: its id (a stem, a DrumSep piece, a curated unit "other/saxophone", a line "vocals~2" or a
    percussion instrument "drums/congas"), whether it has transcribed notes, its children, its parent and all its
    ancestors (from the nearest to the top-level one), its name (`name_of`), the group kind of a group, whether its
    audio is its own or inside its parent's file, and the percussion lanes it holds (`lanes`: the one of a percussion
    instrument, the 1 or 2 of a DrumSep track of percussion drums or of a drums node promoted from a single one). A
    curated unit carries `unit`; a line, its number in `line` and its section's unit. `is_percussion` marks the drums
    the curation took for percussion and their DrumSep tracks. `renamed` is the name the person gave the track (its
    `name` then comes from it)."""

    id: str
    has_notes: bool = False
    children: tuple[TrackNode, ...] = ()
    parent: str | None = None
    ancestors: tuple[str, ...] = ()
    unit: CuratedUnit | None = None
    line: int = 0
    section_unit: CuratedUnit | None = None
    is_percussion: bool = False
    name: NodeName | None = None
    group_kind: GroupKind | None = None
    audio_kind: AudioKind = AudioKind.OWN
    lanes: tuple[str, ...] = ()
    renamed: TrackName | None = None

    def __post_init__(self) -> None:
        if self.parent is not None and not self.ancestors:
            object.__setattr__(self, "ancestors", (self.parent,))
        if self.name is None:
            object.__setattr__(self, "name", _fallback_name(self.id))

    @property
    def kind(self) -> NodeKind:
        return NodeKind.GROUP if self.children else NodeKind.LEAF

    @property
    def is_group(self) -> bool:
        return bool(self.children)

    @property
    def is_shared(self) -> bool:
        return self.audio_kind == AudioKind.SHARED

    @property
    def chosen_instrument(self) -> str | None:
        """The catalog instrument the person renamed the track to; None if they did not, or gave a name of their own."""
        return self.renamed.instrument if self.renamed is not None else None

    def nodes(self) -> Iterator[TrackNode]:
        """The track and all its descendants, each mother before her daughters."""
        yield self
        for child in self.children:
            yield from child.nodes()

    def ids(self) -> tuple[str, ...]:
        return tuple(node.id for node in self.nodes())

    def leaves(self) -> tuple[TrackNode, ...]:
        """The leaves under the node (the node itself if it is one)."""
        return tuple(node for node in self.nodes() if not node.children)

    def depth(self) -> int:
        return len(self.ancestors)


def name_of(node: TrackNode) -> NodeName:
    """The one name of a node: every surface takes it from here (the app translates it with `track_label`)."""
    return node.name or _fallback_name(node.id)


def _fallback_name(track: str) -> NodeName:
    """The name of a node built without one (a selector of a work with no separation, a test double): a stem by its
    English name, anything else by its id."""
    if track in STEM_NAMES:
        return NodeName(NameKind.STEM, track, STEM_NAMES[track])
    if track in DRUM_PIECE_NAMES:
        return NodeName(NameKind.DRUM_PIECE, track, DRUM_PIECE_NAMES[track])
    if track == OTHER:
        return NodeName(NameKind.UNIDENTIFIED, track, UNIDENTIFIED_NAME)
    return NodeName(NameKind.STEM, track, track)


def unit_name(unit: CuratedUnit) -> NodeName:
    """A curated unit: the catalog sheet or the name the person answered, otherwise the stored name of its head (or of
    its doubt)."""
    if unit.answer is not None:
        if unit.answer_instrument is not None:
            return NodeName(NameKind.CATALOG, unit.answer_instrument, unit.answer)
        return NodeName(NameKind.ANSWER, unit.head, unit.answer)
    return NodeName(NameKind.HEAD, unit.head, unit.name)


def chosen_name(track: str, renamed: TrackName) -> NodeName:
    """The name the person gave a track: a catalog instrument (translated like any catalog sheet) or their own text."""
    if renamed.instrument is not None:
        return NodeName(NameKind.CATALOG, renamed.instrument, renamed.name)
    return NodeName(NameKind.TYPED, track, renamed.name)


def lane_name(lane: PercussionLane) -> NodeName:
    return NodeName(NameKind.PERCUSSION_LANE, lane.id, lane.name, lane.number)


def percussion_track_name(lanes: tuple[PercussionLane, ...], number: int) -> NodeName:
    """The name of a DrumSep track of percussion drums from the lanes it was named after: its lane, "Cowbell or agogo
    and Snare" for 2, or "Unidentified percussion" for none (`number` when there are several, 0 otherwise)."""
    if not lanes:
        return NodeName(NameKind.UNIDENTIFIED_PERCUSSION, UNIDENTIFIED_PERCUSSION_KEY, UNIDENTIFIED_PERCUSSION_NAME,
                        number)
    if len(lanes) == 1:
        return lane_name(lanes[0])
    parts = tuple(lane_name(lane) for lane in lanes)
    return NodeName(NameKind.PERCUSSION_PAIR, "+".join(lane.id for lane in lanes),
                    PERCUSSION_PAIR_PATTERN.format(first=parts[0].english, second=parts[1].english), parts=parts)


NamedPercussionTrack = tuple[str, tuple[PercussionLane, ...], NodeName]


def named_percussion_tracks(tracks: PercussionTracks,
                            present: Container[str] | None = None) -> list[NamedPercussionTrack]:
    """The DrumSep tracks of percussion drums (those in `present`, all by default) with their lanes and name, in the
    order of the tree: the order of the lanes table, the unidentified ones last. The one place that orders and names
    them, for the tree and for the row of the separation that found them."""
    known = {lane.id: lane for lane in load_lanes()}
    is_numbered = unidentified_count(tracks) > 1
    named = []
    unnamed = 0
    for track, lane_ids in tracks.items():
        unnamed += not lane_ids
        if present is not None and track not in present:
            continue
        lanes = tuple(known[lane_id] for lane_id in lane_ids)
        order = lane_order(lanes[0]) if lanes else len(known) + unnamed
        named.append((order, track, lanes, percussion_track_name(lanes, unnamed if is_numbered else 0)))
    named.sort(key=lambda entry: entry[0])
    return [(track, lanes, name) for _, track, lanes, name in named]


def drums_name(curated: CuratedTracks | None) -> NodeName:
    """The drums node is named by the verdict: drum kit, percussion or doubtful; without a curation, "Drums"."""
    stems = None if curated is None else curated.stems
    if stems is None:
        return _fallback_name(DRUM_TRACK)
    if stems.is_drums_doubtful:
        key = DRUMS_DOUBTFUL_NAME_KEY
    else:
        key = PERCUSSION_NAME_KEY if stems.is_percussion else DRUM_KIT_NAME_KEY
    return NodeName(NameKind.GROUP_KIND, key, GROUP_KIND_NAMES[key])


@dataclass(frozen=True)
class CatalogInstrument:
    """What the Play along panel needs from a catalog sheet: id, visible name and family."""

    id: str
    name: str
    family: str


@dataclass(frozen=True)
class PartChoice:
    """What happens when an instrument is chosen in Play along: which track is turned off and, if it is not its own,
    inside which one it sounds (the residue `other`: "the background mix")."""

    track: str | None
    instrument: str | None = None
    sounds_inside: str | None = None


def build_track_tree(manifest: StemsManifest | None, parts_with_notes: frozenset[str] = frozenset(),
                     curated: CuratedTracks | None = None, lines: dict[str, str] | None = None,
                     percussion_lanes: Mapping[str, int] | None = None,
                     percussion_tracks: PercussionTracks | None = None,
                     track_names: Mapping[str, TrackName] | None = None) -> tuple[TrackNode, ...]:
    """The work's tracks in their order (R7); empty if the work was not separated. `lines` are the lines shown as
    tracks (line to section, see `shown_lines`), `percussion_lanes` the hits of each instrument the drums
    transcription found (`lanes` of the drums entry of tracks.json; None before it), `percussion_tracks` the
    DrumSep tracks of percussion drums with their lanes (percussion.json; None when they were not split) and
    `track_names` the names the person gave tracks (work.json), by key."""
    if manifest is None:
        return ()
    builder = _TreeBuilder(manifest, parts_with_notes, curated, lines or {}, percussion_lanes or {},
                           percussion_tracks or {})
    tree = builder.build()
    return tuple(_renamed(node, track_names) for node in tree) if track_names else tree


@dataclass
class _TreeBuilder:
    manifest: StemsManifest
    parts_with_notes: frozenset[str]
    curated: CuratedTracks | None
    lines: dict[str, str]
    percussion_lanes: Mapping[str, int]
    percussion_tracks: PercussionTracks

    def __post_init__(self) -> None:
        # R1: a parent whose children were separated is a node even without a file of its own (DrumSep pieces of a
        # work whose drums track is gone).
        names = {stem.name for stem in self.manifest.stems}
        self.present = names | {parent for parent, children in STEM_CHILDREN.items() if names & set(children)}

    def build(self) -> tuple[TrackNode, ...]:
        tree: list[TrackNode] = []
        for name in TOP_LEVEL_ORDER:
            if name not in self.present or (self.curated is not None and not self.curated.is_stem_kept(name)):
                continue
            if name == OTHER:
                tree.extend(self._other_nodes())
            elif name == DRUM_TRACK:
                tree.append(self._drums_node())
            elif name == VOCALS:
                tree.append(self._voices_node())
            else:
                tree.append(self._leaf(name, self._stem_name(name)))
        return tuple(_placed(node, None, ()) for node in tree)

    def _leaf(self, track: str, name: NodeName, **fields) -> TrackNode:
        return self._with_lines(TrackNode(track, track in self.parts_with_notes, name=name, **fields))

    def _with_lines(self, node: TrackNode) -> TrackNode:
        """A section shown as its lines (R5) is a group of them; a single line is never shown."""
        numbered = sorted((int(line.rsplit(LINE_SEPARATOR, 1)[1]), line) for line, section in self.lines.items()
                          if section == node.id)
        if len(numbered) < 2:
            return node
        children = tuple(TrackNode(line, line in self.parts_with_notes, line=number, section_unit=node.unit,
                                   name=NodeName(NameKind.LINE, line, f"{node.name.english} {number}", number,
                                                 node.name))
                         for number, line in numbered)
        return replace(node, children=children, group_kind=GroupKind.SECTION,
                       has_notes=node.has_notes or any(child.has_notes for child in children))

    def _voices_node(self) -> TrackNode:
        children = tuple(self._leaf(child, _fallback_name(child))
                         for child in STEM_CHILDREN[VOCALS] if child in self.present)
        return _group(self._leaf(VOCALS, _fallback_name(VOCALS)), children, GroupKind.VOICES)

    def _stem_name(self, stem: str) -> NodeName:
        """A first-pass track: named by what the person answered it is (a piano track that is a bandoneon), otherwise
        by its own name."""
        stems = None if self.curated is None else self.curated.stems
        answer = None if stems is None else stems.stem_answers.get(stem)
        if answer is None:
            return _fallback_name(stem)
        if answer.instrument is not None:
            return NodeName(NameKind.CATALOG, answer.instrument, answer.choice)
        return NodeName(NameKind.ANSWER, stem, answer.choice)

    def _drums_node(self) -> TrackNode:
        is_percussion = self.curated is not None and self.curated.is_percussion
        name = drums_name(self.curated)
        drums = TrackNode(DRUM_TRACK, DRUM_TRACK in self.parts_with_notes, name=name, is_percussion=is_percussion)
        if self.curated is not None and self.curated.stems is not None and self.curated.stems.is_drums_doubtful:
            return drums
        has_notes = drums.has_notes
        if is_percussion and self.percussion_tracks:
            return self._percussion_tracks_node(drums)
        if is_percussion:
            return _group(drums, self._lane_nodes(has_notes, beside_kit=False), GroupKind.PERCUSSION_SET)
        pieces = tuple(TrackNode(piece, has_notes or piece in self.parts_with_notes,
                                 name=NodeName(NameKind.DRUM_PIECE, piece, DRUM_PIECE_NAMES[piece]))
                       for piece in STEMS_FROM_DRUMS if piece in self.present)
        if len(pieces) < 2:
            return drums
        lanes = self._lane_nodes(has_notes, beside_kit=True)
        if len(lanes) > 1:
            percussion = TrackNode(PERCUSSION_SET_TRACK, has_notes, audio_kind=AudioKind.SHARED,
                                   name=NodeName(NameKind.GROUP_KIND, PERCUSSION_NAME_KEY,
                                                 GROUP_KIND_NAMES[PERCUSSION_NAME_KEY]))
            lanes = (_group(percussion, lanes, GroupKind.PERCUSSION_SET),)
        return _group(drums, (*pieces, *lanes), GroupKind.DRUM_KIT)

    def _percussion_tracks_node(self, drums: TrackNode) -> TrackNode:
        """Percussion split by DrumSep: one child per kept track (`own` audio), named after the lanes it holds
        (percussion.json), in the order of the table and the unidentified ones last. A single one names the drums
        instead (the drums file holds all of it)."""
        held = held_lanes(self.percussion_tracks)
        children = [TrackNode(track, drums.has_notes or track in self.parts_with_notes, name=name, is_percussion=True,
                              lanes=held[track])
                    for track, _, name in named_percussion_tracks(self.percussion_tracks, self.present)]
        if len(children) == 1:
            return replace(drums, name=children[0].name, lanes=children[0].lanes)
        return _group(drums, tuple(children), GroupKind.PERCUSSION_SET)

    def _lane_nodes(self, has_notes: bool, beside_kit: bool) -> tuple[TrackNode, ...]:
        """The percussion instruments the drums transcription found with enough hits, in the order of the table; beside
        a drum kit, without those that are a kit piece (their hits are the piece's)."""
        known = {lane.id: lane for lane in load_lanes()}
        lanes = []
        for lane_id, hits in self.percussion_lanes.items():
            if hits < MIN_PERCUSSION_CHILD_HITS:
                continue
            lane = known.get(lane_id) or _unknown_lane(lane_id)
            if lane is None or (beside_kit and lane.kit_lane):
                continue
            lanes.append(lane)
        return tuple(TrackNode(percussion_child(lane.id), has_notes, name=lane_name(lane),
                               audio_kind=AudioKind.SHARED, lanes=(lane.id,))
                     for lane in sorted(lanes, key=lane_order))

    def _other_nodes(self) -> tuple[TrackNode, ...]:
        """R1, R8: the units found in "other" at the top level; with none, `other` itself as one leaf."""
        units = () if self.curated is None else self.curated.units
        if not units:
            return (self._leaf(OTHER, NodeName(NameKind.UNIDENTIFIED, OTHER, UNIDENTIFIED_NAME)),)
        return tuple(self._unit_node(unit) for unit in units)

    def _unit_node(self, unit: CuratedUnit) -> TrackNode:
        node = self._leaf(unit.key, unit_name(unit), unit=unit)
        if node.children:
            return node
        return _group(node, tuple(self._unit_node(child) for child in unit.children), GroupKind.FAMILY)


def _group(node: TrackNode, children: tuple[TrackNode, ...], kind: GroupKind) -> TrackNode:
    """R2: a group of 2 or more children; with one, that child in its place (a shared child keeps the group's id and
    file: it is the only sound in it); with none, the node alone."""
    if not children:
        return node
    if len(children) == 1:
        (child,) = children
        if child.is_shared:
            return replace(node, name=child.name, lanes=child.lanes, has_notes=node.has_notes or child.has_notes)
        return child
    return replace(node, children=children, group_kind=kind,
                   has_notes=node.has_notes or any(child.has_notes for child in children))


def _placed(node: TrackNode, parent: str | None, ancestors: tuple[str, ...]) -> TrackNode:
    """The node with its parent and ancestors set, and its children placed under it."""
    inner = (node.id, *ancestors)
    return replace(node, parent=parent, ancestors=ancestors,
                   children=tuple(_placed(child, node.id, inner) for child in node.children))


def _renamed(node: TrackNode, track_names: Mapping[str, TrackName]) -> TrackNode:
    """The node with the names the person gave it and its descendants: the lines of a renamed section take its new
    name ("Flute 2") unless a line was renamed itself."""
    renamed = track_names.get(node.id)
    name = chosen_name(node.id, renamed) if renamed is not None else node.name
    children = []
    for child in node.children:
        if child.line and renamed is not None:
            child = replace(child, name=replace(child.name, text=f"{name.english} {child.line}", section=name))
        children.append(_renamed(child, track_names))
    return replace(node, name=name, renamed=renamed, children=tuple(children))


def _unknown_lane(lane_id: str) -> PercussionLane | None:
    """An unnamed lane ("percussion-3") by its id; None for an id the table does not know."""
    prefix = "percussion-"
    number = lane_id.removeprefix(prefix)
    return unknown_lane(int(number)) if lane_id.startswith(prefix) and number.isdigit() else None


# ---------------------------------------------------------------- reading a work

@dataclass(frozen=True)
class WorkTracks:
    """A work's tree and what the mixer needs from it: the curated tracks it was read with, the lines shown (line to
    section) and the ones that are not clean, and the residue."""

    tree: tuple[TrackNode, ...] = ()
    curated: CuratedTracks | None = None
    lines: dict[str, str] = field(default_factory=dict)
    dirty_lines: frozenset[str] = frozenset()

    def curated_mix(self) -> CuratedMix:
        """The tree as the mixer reads it (`mix_state.CuratedMix`): units, folds, residue, lines and shared nodes."""
        base = self.curated.mix() if self.curated is not None else CuratedMix()
        shared = {node.id: node.parent for node in walk(self.tree) if node.is_shared and node.parent is not None}
        return replace(base, lines=dict(self.lines), dirty_lines=self.dirty_lines, shared=shared)


def shown_lines(curated: CuratedTracks | None, tracks_manifest: dict,
                grouping: GroupingSettings = DEFAULT_GROUPING) -> tuple[dict[str, str], frozenset[str]]:
    """R5: the lines that are tracks (line to section) and those of them that are not clean, from tracks.json: a
    section's lines show when the person split it, or automatically when they are all clean (`are_lines_split`)."""
    by_section: dict[str, list[tuple[str, bool]]] = {}
    for track, entry in tracks_manifest.get("tracks", {}).items():
        if isinstance(entry, dict) and entry.get("origin", {}).get("kind") == ORIGIN_SECTION_LINE:
            by_section.setdefault(str(entry["origin"]["section"]), []).append((track, bool(entry.get("is_clean"))))
    lines: dict[str, str] = {}
    dirty: set[str] = set()
    for section, entries in by_section.items():
        decision = curated.section_decision(section) if curated is not None else None
        if are_lines_split(decision, [is_clean for _, is_clean in entries], grouping):
            lines.update({line: section for line, _ in entries})
            dirty.update(line for line, is_clean in entries if not is_clean)
    return lines, frozenset(dirty)


def shown_sections(curated: CuratedTracks | None, tracks_manifest: dict,
                   grouping: GroupingSettings | None = None) -> frozenset[str]:
    """The sections shown as their lines (R5), with the person's grouping settings (by default, those of the
    environment): what reads the lines' audio (the mix, the spectrograms) asks for these."""
    lines, _ = shown_lines(curated, tracks_manifest, grouping or read_grouping_settings())
    return frozenset(lines.values())


def drum_lanes(tracks_manifest: dict) -> dict[str, int]:
    """The hits of each instrument the drums transcription found (`lanes` of its tracks.json entry), none before it."""
    entry = tracks_manifest.get("tracks", {}).get(DRUM_TRACK)
    lanes = entry.get("lanes") if isinstance(entry, dict) else None
    return {str(lane): int(hits) for lane, hits in lanes.items()} if isinstance(lanes, dict) else {}


def read_work_tracks(work_root: Path, grouping: GroupingSettings | None = None,
                     parts_with_notes: frozenset[str] | None = None) -> WorkTracks:
    """The work's tree from its files, read with the person's grouping settings (by default, those of the environment
    the app gives its steps). `parts_with_notes` are the tracks with notes (by default, those whose notes file
    exists). A curation.json or tracks.json of an older format counts as none; a broken one raises CodedError."""
    paths = WorkPaths(Path(work_root))
    grouping = grouping or read_grouping_settings()
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return WorkTracks()
    curated = read_current_curated_tracks(paths.curation_file, grouping)
    tracks_manifest = read_current_tracks_manifest(paths)
    lines, dirty = shown_lines(curated, tracks_manifest, grouping)
    if parts_with_notes is None:
        parts_with_notes = frozenset(track for track in tracks_manifest["tracks"]
                                     if track_notes_file(paths, track).is_file())
    tree = build_track_tree(manifest, parts_with_notes, curated, lines, drum_lanes(tracks_manifest),
                            read_percussion_tracks_or_none(paths.percussion_tracks_file), read_track_names(paths))
    return WorkTracks(tree, curated, lines, dirty)


# The field of a note of a group that says which of its leaves it belongs to (for its color).
LEAF_FIELD = "leaf"


def is_drum_kit(tree: tuple[TrackNode, ...]) -> bool:
    drums = find_node(tree, DRUM_TRACK)
    return drums is not None and drums.group_kind == GroupKind.DRUM_KIT


def read_leaf_notes(paths: WorkPaths, track: str, beside_kit: bool = False,
                    lanes: tuple[str, ...] = ()) -> list[dict]:
    """The notes of one track: its notes file, or for a drum piece or a percussion instrument the drums' notes of its
    lanes (`track_notes.derived_notes`; `beside_kit` when the drums are a drum kit, `lanes` those a node holds). Empty
    while it has none. Raises CodedError if the file is broken."""
    source = DRUM_TRACK if is_derived_track(track) else track
    path = track_notes_file(paths, source)
    if not path.is_file():
        return []
    notes, _pedal = read_notes_file(path)
    return derived_notes(notes, track, beside_kit, lanes) if is_derived_track(track) else notes


def read_node_notes(paths: WorkPaths, node: TrackNode, tree: tuple[TrackNode, ...]) -> list[dict]:
    """The notes of a node (section 4.3 of the tree contract): a leaf's own; a group's, the union of its leaves, each
    note tagged with its leaf (`LEAF_FIELD`). A group transcribed as a whole (the drums) reads its own notes and tags
    each one with the leaf it belongs to, or with itself when no leaf holds it (a percussion instrument with fewer
    hits than MIN_PERCUSSION_CHILD_HITS)."""
    beside_kit = is_drum_kit(tree)
    if not node.children:
        return read_leaf_notes(paths, node.id, beside_kit, node.lanes)
    leaves = node.leaves()
    if not track_notes_file(paths, node.id).is_file() or not all(is_derived_track(leaf.id) for leaf in leaves):
        return [{**note, LEAF_FIELD: leaf.id} for leaf in leaves
                for note in read_leaf_notes(paths, leaf.id, beside_kit, leaf.lanes)]
    own = read_leaf_notes(paths, node.id, beside_kit, node.lanes)
    owners = {}
    for leaf in leaves:
        owners.update({id(note): leaf.id for note in derived_notes(own, leaf.id, beside_kit, leaf.lanes)})
    return [{**note, LEAF_FIELD: owners.get(id(note), node.id)} for note in own]


def walk(tree: tuple[TrackNode, ...]) -> Iterator[TrackNode]:
    """All the tracks of the tree, each mother before her daughters."""
    for node in tree:
        yield from node.nodes()


def visible_nodes(tree: tuple[TrackNode, ...], open_ids) -> tuple[TrackNode, ...]:
    """The tracks a selector shows with the families `open_ids` open: every top-level track and each child whose
    mothers are all open, each mother before her daughters."""
    opened = set(open_ids)
    return tuple(node for node in walk(tree) if all(ancestor in opened for ancestor in node.ancestors))



@dataclass(frozen=True)
class TreeRow:
    """A row of a track selector: the track, how many of its families it goes in under and whether it is only the
    title of a family the selector does not offer as a choice (Vocals, when the Part menu offers its lead and backing
    instead)."""

    track: str
    depth: int
    is_title: bool = False


def tree_rows(tree: tuple[TrackNode, ...], tracks: Sequence[str]) -> tuple[TreeRow, ...]:
    """The `tracks` of a selector in the tree's order, each child under its family: a family that is not one of them
    but has some of its children comes as a title; tracks the tree does not know go last, at the top."""
    offered = set(tracks)
    shown = {node.id for node in walk(tree) if any(track in offered for track in node.ids())}
    rows = [TreeRow(node.id, sum(ancestor in shown for ancestor in node.ancestors), node.id not in offered)
            for node in walk(tree) if node.id in shown]
    return (*rows, *(TreeRow(track, 0) for track in tracks if track not in shown))

# Play along needs something left to play over: at least this many tracks the curation kept (in any mode).
MIN_PLAY_ALONG_TRACKS = 2


def has_mixer(tree: tuple[TrackNode, ...], curated: CuratedTracks | None = None) -> bool:
    """There is a mixer (the Tracks panel) with more than one track, or in a separated work whose curation left one
    or none: the panel is where its discarded tracks are recovered and the sensitivity changes. A work without
    separated tracks has a single track, the whole recording."""
    return len(tree) > 1 or (curated is not None and curated.stems is not None)


def can_play_along(tree: tuple[TrackNode, ...]) -> bool:
    """Play along only with at least MIN_PLAY_ALONG_TRACKS kept tracks: with a single one (a piano solo where everything
    else went to Discarded) muting your part leaves nothing to play over."""
    return len(tree) >= MIN_PLAY_ALONG_TRACKS


def selectable_parts(tree: tuple[TrackNode, ...]) -> tuple[str, ...]:
    """Tracks that are chosen as "my part", in the tree's order: each group and then its children (Vocals, then lead
    and choirs; Drums, then its pieces or its percussion instruments; a family, then its instruments; a section, then
    its lines). Choosing a group is choosing its whole track; choosing a child, that child alone."""
    return tuple(node.id for node in walk(tree))


def find_node(tree: tuple[TrackNode, ...], track: str) -> TrackNode | None:
    """The tree's track `track`, mother or daughter; None if the work does not have it."""
    return next((node for node in walk(tree) if node.id == track), None)


def track_ids(tree: tuple[TrackNode, ...]) -> frozenset[str]:
    """Ids of all the tree's tracks, mothers and daughters."""
    return frozenset(node.id for node in walk(tree))


def part_choice(node: TrackNode) -> PartChoice:
    """Choosing a track as my part: a curated unit carries the instrument suggested by its head."""
    return PartChoice(node.id, node.unit.instrument if node.unit is not None else None)


def choose_instrument(instrument: CatalogInstrument, tree: tuple[TrackNode, ...],
                      residue: str | None = None) -> PartChoice:
    """Choosing a catalog instrument in Play along. It sounds in its curated unit if it exists, in the track it belongs
    to if the work has it (a solo voice in the lead), otherwise inside the `other` leaf ("Unidentified instruments")
    or the residue of "other" (`residue`, "the background mix", which has no strip to turn off), with the notice.
    Without any of those there is nothing to turn off (`track` None)."""
    present = track_ids(tree)
    if instrument.id in present:
        return PartChoice(instrument.id, instrument.id)
    unit = next((node for node in walk(tree) if node.unit is not None and instrument.id in node.unit.instruments),
                None)
    if unit is not None:
        return PartChoice(unit.id, instrument.id)
    for track, natives in NATIVE_INSTRUMENTS.items():
        if instrument.id in natives and track in present:
            return PartChoice(track, instrument.id)
    if instrument.family == VOICE_FAMILY:
        lead = next((track for track in ("lead_vocals", VOCALS) if track in present), None)
        if lead is not None:
            return PartChoice(lead, instrument.id, None if instrument.id not in NATIVE_INSTRUMENTS["backing_vocals"]
                              else lead)
    if OTHER in present:
        return PartChoice(OTHER, instrument.id, OTHER)
    return PartChoice(None, instrument.id, residue)


def normalized(text: str) -> str:
    """Lowercase without accents: "violin" finds "Violín"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(character for character in decomposed if not unicodedata.combining(character))


def search_instruments(instruments: tuple[CatalogInstrument, ...], query: str) -> tuple[CatalogInstrument, ...]:
    """Instruments whose name or id contains each word of the search, regardless of case or accents."""
    words = normalized(query).split()
    if not words:
        return ()
    return tuple(instrument for instrument in instruments
                 if all(word in normalized(instrument.name) or word in instrument.id for word in words))


def family_counts(instruments: tuple[CatalogInstrument, ...], families: tuple[str, ...]) -> dict[str, int]:
    """How many instruments each family has, in the given order."""
    counts = {family: 0 for family in families}
    for instrument in instruments:
        if instrument.family in counts:
            counts[instrument.family] += 1
    return counts


def track_settings(state: MixState, track: str) -> TrackSettings:
    return state.tracks.get(track, TrackSettings())


def holding_track(tree: tuple[TrackNode, ...], head: DiscardedHead) -> TrackNode | None:
    """The track whose sound holds a unit the person removed: the nearest of the units that held it that is still a
    track (a family keeps the sound of a member taken out of it). None when it is the background mix, which is no
    track."""
    return next((node for key in head.containers if (node := find_node(tree, key)) is not None), None)


def removal_holder(tree: tuple[TrackNode, ...], node: TrackNode,
                   grouping: GroupingSettings = DEFAULT_GROUPING) -> TrackNode | None:
    """The track that will keep a unit's sound once the person removes it: its family, unless the family, left with a
    single member it still shows as, gives way to that member (R2), and then the family's parent. None when it is the
    background mix. Once removed, `holding_track` gives the same track."""
    parent = find_node(tree, node.parent) if node.parent is not None else None
    unit = parent.unit if parent is not None else None
    if unit is not None and len(unit.members) == 2 and is_family_split(unit.split_decision, unit.explained, 1,
                                                                        grouping):
        parent = find_node(tree, parent.parent) if parent.parent is not None else None
    return parent


def locking_group(tree: tuple[TrackNode, ...], node: TrackNode, state: MixState) -> TrackNode | None:
    """The group whose file holds the sound of a shared track (a percussion instrument) while they play their
    recording: the track cannot be changed alone until it or a group above it plays as MIDI, where each one sounds
    apart. None for a track with audio of its own or one that plays as MIDI."""
    if not node.is_shared:
        return None
    if any(track_settings(state, track).source == TrackSource.MIDI for track in (node.id, *node.ancestors)):
        return None
    return next((group for group in (find_node(tree, ancestor) for ancestor in node.ancestors)
                 if group is not None and not group.is_shared), None)


def locked_tracks(tree: tuple[TrackNode, ...], state: MixState) -> dict[str, TrackNode]:
    """Every track that cannot be changed alone now (`locking_group`), with the group that holds its sound."""
    groups = {node.id: locking_group(tree, node, state) for node in walk(tree)}
    return {track: group for track, group in groups.items() if group is not None}


def is_inherited_mute(state: MixState, node: TrackNode) -> bool:
    """A daughter is silent because her mother (or a mother of her mother) is on M: muting the mother mutes the
    daughters."""
    return any(track_settings(state, ancestor).is_muted for ancestor in node.ancestors)


def audible_tracks(tree: tuple[TrackNode, ...], gains: dict[str, float],
                   meter_gains: dict[str, float]) -> frozenset[str]:
    """The tracks that are heard now, to dim the lanes that are not. It does not repeat the mix's rules: it comes
    from the gains the mix computes (`mix_state.source_gains` and `meter_gains`). A track sounds if its file sounds, a
    daughter's or a mother's (a mother sounds through her daughters and the daughters with her); a curated unit, if it
    sounds with its family (`meter_gains`)."""
    def level(node: TrackNode) -> float:
        return meter_gains.get(node.id, 0.0) if node.unit is not None else gains.get(node.id, 0.0)

    audible = set()
    for node in walk(tree):
        if node.unit is not None:
            related = (node,)
        else:
            related = (node, *walk(node.children), *(find_node(tree, ancestor) for ancestor in node.ancestors))
        if any(related_node is not None and level(related_node) > 0 for related_node in related):
            audible.add(node.id)
    return frozenset(audible)


def active_preset(state: MixState) -> MixPreset | None:
    """The shortcut that describes the current state, or None if the user changed it by hand afterwards."""
    soloed = {name for name, settings in state.tracks.items() if settings.is_soloed}
    is_any_muted = any(settings.is_muted for settings in state.tracks.values())
    is_any_lowered = any(settings.volume_percent != TrackSettings().volume_percent
                         for settings in state.tracks.values())
    part = state.your_part.track
    if state.is_your_part_enabled:
        return MixPreset.WITHOUT_MY_PART if part is not None and not soloed else None
    if part is not None and soloed == {part}:
        return MixPreset.ONLY_MY_PART
    if not soloed and not is_any_muted and not is_any_lowered:
        return MixPreset.ALL
    return None
