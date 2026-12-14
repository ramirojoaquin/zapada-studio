"""The mixer's track tree and the rules of Play along, without Qt.

`build_track_tree` is the only place that builds a work's tracks from `stems.json`: Drums with its pieces, Voices with
lead and choirs, the rest of the mix's tracks and, inside Others, the curated units of `curation.json` (isolated
instruments of `other`, with their families). The mix tracks that the curation sent to Discarded are not rows (they keep
sounding in the mix) and orchestral percussion is a single track, without pieces. The rest are pure rules that the
Tracks panel and the Play along one use.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

from zapada.audio.mix_state import MixPreset, MixState, TrackSettings
from zapada.separation.curated_tracks import CuratedTracks, CuratedUnit
from zapada.separation.stems import OTHERS_STEM, STEM_CHILDREN, STEMS_FROM_MIX, StemsManifest
from zapada.transcription.section_split import LINE_SEPARATOR

VOCALS = "vocals"
OTHER = OTHERS_STEM
# Order of the top-level tracks in the panel (the approved mockup's): vocals and drums first, then the rest of the
# stems of the mix.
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


@dataclass(frozen=True)
class TrackNode:
    """A panel track: its id (the stem's name, or the key of a curated unit like "other/saxophone"), whether it has
    transcribed notes, its daughters, its mother and all its mothers (from the nearest to the top-level one). A
    curated unit carries `unit`; a section line (Choir 1), its number in `line` and its mother is the section."""

    id: str
    has_notes: bool = False
    children: tuple[TrackNode, ...] = ()
    parent: str | None = None
    ancestors: tuple[str, ...] = ()
    unit: CuratedUnit | None = None
    line: int = 0
    section_unit: CuratedUnit | None = None
    is_percussion: bool = False

    def __post_init__(self) -> None:
        if self.parent is not None and not self.ancestors:
            object.__setattr__(self, "ancestors", (self.parent,))

    def nodes(self) -> Iterator[TrackNode]:
        """The track and all its descendants, each mother before her daughters."""
        yield self
        for child in self.children:
            yield from child.nodes()

    def ids(self) -> tuple[str, ...]:
        return tuple(node.id for node in self.nodes())

    def depth(self) -> int:
        return len(self.ancestors)


@dataclass(frozen=True)
class CatalogInstrument:
    """What the Play along panel needs from a catalog sheet: id, visible name and family."""

    id: str
    name: str
    family: str


@dataclass(frozen=True)
class PartChoice:
    """What happens when an instrument is chosen in Play along: which track is turned off and, if it is not its own,
    inside which one it sounds."""

    track: str | None
    instrument: str | None = None
    sounds_inside: str | None = None


def build_track_tree(manifest: StemsManifest | None, parts_with_notes: frozenset[str] = frozenset(),
                     curated: CuratedTracks | None = None,
                     lines: dict[str, str] | None = None) -> tuple[TrackNode, ...]:
    """The work's tracks in the panel's order; empty if the work was not separated. A mother track carries as
    daughters the pieces the manifest brings (Drums in its 6 pieces, Voices in lead and choirs) and Others the curated
    units (a curated family, like Winds, with its instruments). A section split into lines (`lines`, line to section,
    in order) carries them as daughters, like the drums' pieces."""
    tree = _bare_tree(manifest, parts_with_notes, curated)
    return tuple(_with_lines(node, lines or {}, parts_with_notes) for node in tree)


def _with_lines(node: TrackNode, lines: dict[str, str], parts_with_notes: frozenset[str]) -> TrackNode:
    children = tuple(_with_lines(child, lines, parts_with_notes) for child in node.children)
    ancestors = (node.id, *node.ancestors)
    numbered = sorted((int(line.rsplit(LINE_SEPARATOR, 1)[1]), line) for line, section in lines.items()
                      if section == node.id)
    children += tuple(TrackNode(line, line in parts_with_notes, (), node.id, ancestors, None, number, node.unit)
                      for number, line in numbered)
    return replace(node, children=children)


def _bare_tree(manifest: StemsManifest | None, parts_with_notes: frozenset[str],
               curated: CuratedTracks | None) -> tuple[TrackNode, ...]:
    if manifest is None:
        return ()
    present = {stem.name for stem in manifest.stems}
    is_percussion = curated is not None and curated.is_percussion
    tree = []
    for name in TOP_LEVEL_ORDER:
        if name not in present or (curated is not None and not curated.is_stem_kept(name)):
            continue
        if name == OTHER and curated is not None:
            children = tuple(_unit_node(unit, (OTHER,), parts_with_notes) for unit in curated.units)
        elif name == "drums" and is_percussion:
            children = ()
        else:
            children = tuple(TrackNode(child, child in parts_with_notes, parent=name)
                             for child in CHILDREN_OF.get(name, ()) if child in present)
        has_notes = name in parts_with_notes or any(child.has_notes for child in children)
        tree.append(TrackNode(name, has_notes, children, is_percussion=name == "drums" and is_percussion))
    return tuple(tree)


def _unit_node(unit: CuratedUnit, ancestors: tuple[str, ...], parts_with_notes: frozenset[str]) -> TrackNode:
    children = tuple(_unit_node(child, (unit.key, *ancestors), parts_with_notes) for child in unit.children)
    return TrackNode(unit.key, unit.key in parts_with_notes, children, ancestors[0], ancestors, unit)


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
    """Tracks that are chosen as "my part", in the tree's order: each family and then its children (Vocals, then lead
    and choirs; Drums, then its pieces; Other, then each curated unit; a section, then its lines). Choosing a family
    is choosing its whole track; choosing a child, that child alone."""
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


def choose_instrument(instrument: CatalogInstrument, tree: tuple[TrackNode, ...]) -> PartChoice:
    """Choosing a catalog instrument in Play along. It sounds in its curated unit if it exists, in the track it belongs
    to if the work has it (a solo voice in the lead) and otherwise inside Others, with the notice. Without any of
    those tracks there is nothing to turn off (`track` None)."""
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
    return PartChoice(None, instrument.id)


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
