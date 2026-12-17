"""The notes of a part that is a group of the track tree or a leaf derived from the drums, read from the sources the
work view already loads: a group joins its leaves' notes and keeps each leaf's apart (the viewers color them by
child); a drum piece or a percussion instrument keeps the drums' notes of its lane, with the same rule that writes
them (`track_notes.derived_notes`)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from zapada.app.viewers.note_index import HandNoteIndex, NoteArrays
from zapada.audio.track_tree import TrackNode
from zapada.transcription.glides import join_glide_paths
from zapada.transcription.track_notes import (
    DRUM_TRACK,
    PERCUSSION_SET_TRACK,
    derived_notes,
    is_derived_track,
    track_source,
)
from zapada.works.parts import REASON_DERIVED, REASON_GROUP, Part

SourceLookup = Callable[[str], HandNoteIndex | None]


@dataclass(frozen=True)
class NodeNotes:
    """The notes of a part: all of them, and those of each leaf under it in the tree's order (a leaf's own when the part
    is a leaf)."""

    whole: HandNoteIndex | None
    leaves: tuple[tuple[TrackNode, HandNoteIndex | None], ...] = ()


def is_node_part(part: Part | None) -> bool:
    """Whether the notes of the part come from its node: a group or a leaf derived from the drums."""
    return part is not None and part.reason in (REASON_GROUP, REASON_DERIVED) and part.node is not None


def is_drums_based(node: TrackNode) -> bool:
    """The notes of the node are in the drums' notes file (the drums themselves or what derives from them)."""
    return node.id == DRUM_TRACK or is_derived_track(node.id)


def node_sources(part: Part | None) -> tuple[str, ...]:
    """The note sources a node part reads, to load them (those that exist on disk): the drums' for everything derived
    from them, the leaves' otherwise."""
    if not is_node_part(part):
        return ()
    node = part.node
    if is_drums_based(node):
        return (track_source(DRUM_TRACK),)
    return tuple(track_source(leaf.id) for leaf in node.leaves())


def is_beside_kit(node: TrackNode) -> bool:
    """A percussion instrument or set under the percussion that sits beside a drum kit: it only keeps the notes that
    are no kit piece."""
    return PERCUSSION_SET_TRACK in (node.id, *node.ancestors)


def derive_index(drums: HandNoteIndex, track: str, beside_kit: bool, lanes: tuple[str, ...] = ()) -> HandNoteIndex:
    """The notes of `track` (holding `lanes`, if it holds any) among the drums' ones: the rule is the one of the notes
    themselves, asked once per pitch."""
    pitches = np.unique(drums.pitches)
    kept = [int(pitch) for pitch in pitches if derived_notes([{"pitch": int(pitch)}], track, beside_kit, lanes)]
    mask = np.isin(drums.pitches, kept)
    return HandNoteIndex.from_arrays(NoteArrays(drums.starts[mask], drums.ends[mask], drums.pitches[mask],
                                                drums.velocities[mask], drums.hands[mask]))


def join_indexes(indexes: list[HandNoteIndex]) -> HandNoteIndex | None:
    """The notes of several indexes in one, sorted by (start, pitch) like every index."""
    if not indexes:
        return None
    arrays = [NoteArrays(index.starts, index.ends, index.pitches, index.velocities, index.hands) for index in indexes]
    starts, pitches = np.concatenate([a.starts for a in arrays]), np.concatenate([a.pitches for a in arrays])
    order = np.lexsort((pitches, starts))
    return HandNoteIndex.from_arrays(NoteArrays(
        starts[order], np.concatenate([a.ends for a in arrays])[order], pitches[order],
        np.concatenate([a.velocities for a in arrays])[order], np.concatenate([a.hands for a in arrays])[order],
        join_glide_paths([index.glides for index in indexes])))


def read_node_notes(part: Part, lookup: SourceLookup) -> NodeNotes:
    """The notes of a node part from `lookup`, which gives the index of a loaded source (None while it loads)."""
    node = part.node
    if is_drums_based(node):
        drums = lookup(track_source(DRUM_TRACK))
        if drums is None:
            return NodeNotes(None, tuple((leaf, None) for leaf in node.leaves()))
        beside_kit = is_beside_kit(node)
        whole = drums if node.id == DRUM_TRACK else derive_index(drums, node.id, beside_kit, node.lanes)
        leaves = tuple((leaf, derive_index(drums, leaf.id, is_beside_kit(leaf), leaf.lanes)
                        if is_derived_track(leaf.id) else None) for leaf in node.leaves())
        return NodeNotes(whole, leaves)
    leaves = tuple((leaf, lookup(track_source(leaf.id))) for leaf in node.leaves())
    return NodeNotes(join_indexes([index for _, index in leaves if index is not None]), leaves)
